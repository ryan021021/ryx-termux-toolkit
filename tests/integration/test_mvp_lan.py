"""MVP em 16 passos (v2.1 §26), passos 5 a 12, entre duas redes separadas do Linux.

Cada nó tem o próprio network namespace, com IP, HOME, RYX_HOME, /etc/ssh e sshd só dele; um cabo
virtual (veth) liga os dois. Tudo passa pela CLI de verdade e pela porta 22 do outro IP, nunca por
127.0.0.1.

NÃO conta como aparelho real: os dois nós dividem a máquina, o kernel, o relógio, o disco e o
Python. Wi-Fi, bateria, Android e o sshd do Termux continuam sem prova aqui.

Precisa de root no Linux (sem isso, pula e diz por quê); não precisa do comando `ip`. Nada aparece
na rede da máquina. Os namespaces e o sshd vivem enquanto este processo segura um pipe aberto: se o
teste morrer, até com o sinal 9, o kernel encerra e desfaz tudo; só a pasta temporária sobra.

No nó A, um `sitecustomize` anota cada execução, encurta o prazo da tarefa e a segura no meio
enquanto existir o arquivo `travar`. O nó B roda o ryx sem nenhuma troca.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path

from ryx.core.paths import resolve_paths
from ryx.network import access, mesh_tasks, pairing, ssh
from ryx.network.mesh_tasks import open_queue
from tests.helpers import REPO, write
from tests.integration.test_failures import wait_for
from tests.integration.test_mesh_ssh import _keygen, _sshd

SRC = str(REPO / "src")
IP_A, IP_B = "10.77.0.1", "10.77.0.2"
CONTENT = b"[core]\n"
LEASE_S = 8
NO_VETH = 95  # EOPNOTSUPP: o kernel não tem este tipo de interface
COMMAND_S = 60  # nenhum comando passa disso; o maior espera os 30 s do CALL_TIMEOUT_S

# Faz o que `ip link` e `ip addr` fariam, dentro do namespace onde roda.
NET = """
import fcntl, os, socket, struct, sys

def flags(name, up):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        name = name.encode()
        old = struct.unpack("16sH", fcntl.ioctl(s, 0x8913, struct.pack("16sH14x", name, 0))[:18])[1]
        fcntl.ioctl(s, 0x8914, struct.pack("16sH14x", name, old | 1 if up else old & ~1))

def address(name, ip):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for request, value in ((0x8916, ip), (0x891C, "255.255.255.0")):
            where = struct.pack("HH4s8x", socket.AF_INET, 0, socket.inet_aton(value))
            fcntl.ioctl(s, request, struct.pack("16s16s8x", name.encode(), where))

def attr(kind, data):
    size = 4 + len(data)
    return struct.pack("HH", size, kind) + data + bytes(-size % 4)

def veth(pid):
    '''lan0 aqui, ligada a uma lan0 no namespace do outro processo.'''
    empty, name = bytes(16), attr(3, b"lan0\\0")
    peer = attr(1, empty + name + attr(19, struct.pack("I", pid)))
    body = empty + name + attr(18, attr(1, b"veth\\0") + attr(2, peer))
    with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0) as s:
        s.bind((0, 0))
        s.send(struct.pack("IHHII", 16 + len(body), 16, 0x605, 1, 0) + body)
        code = -struct.unpack("i", s.recv(4096)[16:20])[0]
    if code:
        print(f"veth: {os.strerror(code)}", file=sys.stderr)
        sys.exit(code)

action, *rest = sys.argv[1:]
if action == "veth":
    veth(int(rest[0]))
elif action == "address":
    address("lan0", rest[0])
    flags("lo", True)
    flags("lan0", True)
else:
    flags("lan0", action == "up")
"""

HOOK = f"""
import time
from dataclasses import replace
from pathlib import Path
from ryx.work import taskqueue

here = Path(__file__).parent
real = taskqueue.KINDS["checksum"]

def note(word):
    with (here / "execucoes").open("a") as log:
        log.write(word + "\\n")

def execute(root, args):
    note("inicio")
    while (here / "travar").exists():
        time.sleep(0.02)
    result = real.execute(root, args)
    note("fim")
    return result

needs = real.needs
if (here / "exigir").exists():
    needs = replace(needs, capabilities=("teste.ausente",))
taskqueue.KINDS["checksum"] = replace(
    real, execute=execute, max_runtime_seconds={LEASE_S}, needs=needs
)
"""


class Node:
    """Um aparelho simulado: rede, montagens, pastas e sshd próprios."""

    def __init__(self, case: unittest.TestCase, name: str, ip: str, pythonpath: str) -> None:
        self.case, self.name, self.ip = case, name, ip
        self.root = case.root / name
        self.home = self.root / "home"
        self.home.mkdir(parents=True)
        self.etc = self.root / "etc-ssh"
        self.etc.mkdir()
        _keygen(self.etc / "ssh_host_ed25519_key")
        mine = {"HOME": str(self.home), "RYX_HOME": str(self.root / "ryx")}
        self.paths = resolve_paths(mine)
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("RYX_", "XDG_", "SSH_"))}
        self.env = {**clean, **mine, "PYTHONPATH": pythonpath, "PYTHONIOENCODING": "utf-8"}
        self.sshd: subprocess.Popen | None = None
        self.log = self.root / "sshd.log"
        # `unshare` vira o `sh`, que vira o `cat`: o pid é o mesmo e serve para entrar depois.
        script = 'mount --bind "$1" /etc/ssh && echo pronto && exec cat'
        self.holder = subprocess.Popen(
            ["unshare", "--net", "--mount", "sh", "-c", script, "sh", str(self.etc)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip
        case.addCleanup(self.close)
        if self.holder.stdout.readline().strip() != "pronto":
            raise AssertionError(f"namespace não subiu: {self.holder.stderr.read()}")

    def close(self) -> None:
        try:
            self.power_off()
        finally:
            self.holder.communicate(timeout=10)  # fecha o pipe: o cat termina

    def inside(self, *argv: str) -> list[str]:
        return ["nsenter", "-t", str(self.holder.pid), "--net", "--mount", "--", *argv]

    def net(self, *args: str) -> None:
        done = subprocess.run(
            self.inside(sys.executable, "-I", "-c", NET, *args),
            capture_output=True, text=True, timeout=30, check=False,
        )  # fmt: skip
        if done.returncode == NO_VETH:
            self.case.skipTest(f"o kernel não criou a rede virtual ({done.stderr.strip()})")
        if done.returncode:
            raise AssertionError(f"rede de {self.name}: {args}: {done.stderr}")

    # ---- sshd ------------------------------------------------------------------------------

    def power_on(self, host_key: Path | None = None) -> None:
        config = write(
            self.root / "sshd_config",
            f"Port 22\nListenAddress {self.ip}\n"
            f"HostKey {host_key or '/etc/ssh/ssh_host_ed25519_key'}\n"
            f"PidFile none\nAuthorizedKeysFile {self.home}/.ssh/authorized_keys\n"
            "StrictModes no\nPasswordAuthentication no\nKbdInteractiveAuthentication no\n"
            "PermitRootLogin prohibit-password\nLogLevel VERBOSE\n",
        )
        before = len(self.sshd_log())
        # O `cat` é o processo 1 de um pid namespace: quando ele sai, o kernel mata com o sinal 9
        # o sshd, as sessões e as tarefas que elas rodam, e só então o `unshare` termina.
        script = '"$@" </dev/null & exec cat >/dev/null'
        with self.log.open("ab") as log:
            self.sshd = subprocess.Popen(
                self.inside(
                    "unshare", "--pid", "--fork", "--kill-child",
                    "sh", "-c", script, "sh", _sshd(), "-D", "-e", "-f", str(config),
                ),
                stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
            )  # fmt: skip
        try:
            wait_for(lambda: "Server listening" in self.sshd_log()[before:], "o sshd subir")
        except AssertionError as exc:
            raise AssertionError(f"{exc}\n{self.sshd_log()[before:]}") from None

    def power_off(self) -> None:
        if self.sshd is None:
            return
        self.sshd.stdin.close()
        try:
            self.sshd.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.sshd.kill()  # --kill-child leva o resto junto
            self.sshd.wait(timeout=10)
            raise
        finally:
            self.sshd = None

    def sshd_log(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace") if self.log.exists() else ""

    # ---- ryx -------------------------------------------------------------------------------

    def start(self, *args: str) -> subprocess.Popen:
        proc = subprocess.Popen(
            self.inside(sys.executable, "-m", "ryx", *args),
            env=self.env, cwd=self.home, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
        )  # fmt: skip
        self.case.addCleanup(self._reap, proc)
        return proc

    @staticmethod
    def _reap(proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            proc.kill()
        if not proc.stdout.closed:
            proc.communicate(timeout=10)

    def ryx(self, *args: str, code: int = 0) -> str:
        return self.finish(self.start(*args), code)

    def finish(self, proc: subprocess.Popen, code: int = 0) -> str:
        out, _ = proc.communicate(timeout=COMMAND_S)
        self.case.assertEqual(proc.returncode, code, (self.name, proc.args[7:], out))
        return out

    def identity(self) -> dict[str, str]:
        """O que a pessoa lê na tela deste aparelho."""
        lines = self.ryx("node", "identity").splitlines()
        return dict(line.split(": ", 1) for line in lines)


@unittest.skipUnless(sys.platform == "linux", "network namespace só existe no Linux")
class MvpLanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.geteuid() != 0:
            raise unittest.SkipTest("precisa de root para criar network namespaces")
        needed = ("ssh", "ssh-keygen", "unshare", "nsenter", "mount")
        missing = [name for name in needed if not shutil.which(name)]
        if not _sshd():
            missing.append("sshd")
        if missing:
            raise unittest.SkipTest(f"comando ausente: {', '.join(missing)}")
        probe = subprocess.run(
            ["unshare", "--net", "--mount", "--pid", "--fork", "true"],
            capture_output=True, text=True, timeout=30, check=False,
        )  # fmt: skip
        if probe.returncode:
            raise unittest.SkipTest(f"namespace recusado pelo sistema: {probe.stderr.strip()}")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ryx-lan-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.hook = self.root / "gancho"
        write(self.hook / "sitecustomize.py", HOOK)
        self.a = Node(self, "a", IP_A, f"{self.hook}:{SRC}")
        self.b = Node(self, "b", IP_B, SRC)
        self.a.net("veth", str(self.b.holder.pid))
        for node in (self.a, self.b):
            node.net("address", node.ip)
            node.power_on()
            node.ryx("node", "init", "--apply")
        self.id_a, self.id_b = self.a.identity(), self.b.identity()
        self.peer_a, self.peer_b = self.id_a["node_id"], self.id_b["node_id"]
        write(self.a.paths.config_dir / "config.toml", CONTENT.decode())

    # ---- passos que os testes repetem --------------------------------------------------------

    def pair_args(self, other: Node, seen: dict[str, str], **changes: str) -> list[str]:
        """`ryx node pair` com o que a pessoa leu na tela do outro aparelho."""
        host_key = seen["chave do sshd"].split(" (de ")[0]
        values = {"fingerprint": seen["impressão digital"], "host-key": host_key, **changes}
        return [
            "node", "pair", seen["node_id"], other.name, "--pubkey", seen["chave"],
            "--fingerprint", values["fingerprint"], "--host", other.ip, "--user", "root",
            "--host-key", values["host-key"], "--apply", "--yes",
        ]  # fmt: skip

    def pair(self) -> None:
        self.a.ryx(*self.pair_args(self.b, self.id_b))
        self.b.ryx(*self.pair_args(self.a, self.id_a))

    def pair_and_grant(self) -> None:
        self.pair()
        self.a.ryx("node", "grant", self.peer_b, "checksum", "--apply", "--yes")

    @property
    def submit(self) -> tuple[str, ...]:
        return ("node", "submit", self.peer_a, "checksum", "config.toml", "--apply")

    def executions(self) -> list[str]:
        log = self.hook / "execucoes"
        return log.read_text().split() if log.exists() else []

    def outbox(self) -> list[tuple[str, int]]:
        return [(i["state"], i["attempts"]) for i in mesh_tasks.load_outbox(self.b.paths)]

    def tasks(self) -> list[dict]:
        return open_queue(self.a.paths).list_tasks()

    def assert_result(self, out: str) -> None:
        self.assertIn("SUCCEEDED", out)
        self.assertIn(f"sha256: {hashlib.sha256(CONTENT).hexdigest()}", out)

    def hold_a_task(self) -> tuple[Path, subprocess.Popen]:
        """Deixa uma tarefa de B parada no meio, já rodando em A."""
        hold = write(self.hook / "travar", "")
        sender = self.b.start(*self.submit)
        wait_for(self.executions, "a tarefa começar em A")
        (task,) = self.tasks()
        self.assertEqual(task["state"], "RUNNING")
        self.assertIsNone(sender.poll())
        return hold, sender

    # ---- os passos ---------------------------------------------------------------------------

    def test_passos_5_a_8_parear_conferir_enviar_e_receber(self):
        spaces = {os.readlink(f"/proc/{n.holder.pid}/ns/net") for n in (self.a, self.b)}
        self.assertEqual(len(spaces | {os.readlink("/proc/self/ns/net")}), 3)

        # 6. Impressão digital que não é a da tela do outro aparelho: não pareia.
        wrong = self.pair_args(self.b, self.id_b, fingerprint=self.id_a["impressão digital"])
        self.a.ryx(*wrong, code=1)
        self.assertEqual(pairing.load_peers(self.a.paths), {})
        # 5. Pareia nos dois sentidos, e cada um confirma quem está do outro lado.
        self.pair()
        for here, there, peer in ((self.a, self.b, self.peer_b), (self.b, self.a, self.peer_a)):
            self.assertIn("ONLINE", here.ryx("node", "check", peer))
            self.assertIn(f"node_id: {peer}", here.ryx("node", "call", peer, "status"))
            accepted = f"Accepted publickey for root from {here.ip} "
            self.assertIn(accepted, there.sshd_log())
        # 6. Pareado não é liberado: sem `grant`, A recusa e nada roda.
        self.assertIn("não liberada", self.b.ryx(*self.submit, code=1))
        self.assertEqual((self.executions(), self.tasks()), ([], []))
        self.a.ryx("node", "grant", self.peer_b, "checksum", "--apply", "--yes")
        self.assertIn("roda aqui: checksum", self.a.ryx("node", "list"))
        # 7 e 8. Envia pela rede; o hash que volta é o do arquivo que só existe em A.
        self.assertFalse((self.b.paths.config_dir / "config.toml").exists())
        self.assert_result(self.b.ryx(*self.submit))
        self.assertEqual(self.executions(), ["inicio", "fim"])
        (task,) = self.tasks()
        self.assertEqual((task["state"], task["origin"]["peer"]), ("SUCCEEDED", self.peer_b))
        # 6. Outro aparelho no mesmo IP, com outra chave de sshd: B não entrega nada a ele.
        self.a.power_off()
        _keygen(self.root / "impostor")
        self.a.power_on(self.root / "impostor")
        out = self.b.ryx(*self.submit)
        self.assertIn("Host key verification failed", out)
        self.assertEqual(self.outbox()[-1], ("PENDING", 1))
        self.assertEqual(self.executions(), ["inicio", "fim"])

    def test_passos_9_e_10_worker_morto_no_meio_da_tarefa(self):
        self.pair_and_grant()
        hold, sender = self.hold_a_task()
        self.a.power_off()
        self.assertIn("PENDING", self.b.finish(sender))
        self.assertEqual(self.outbox(), [("PENDING", 1)])
        self.assertIn("OFFLINE", self.b.ryx("node", "check", self.peer_a, code=1))
        self.assertEqual(self.executions(), ["inicio"])
        (task,) = self.tasks()
        lease = datetime.fromisoformat(task["lease_until"])

        # A volta. Antes de o prazo da execução morta vencer, repetir o pedido não abre outra.
        hold.unlink()
        self.a.power_on()
        out = self.b.ryx("node", "sync", "--apply")
        self.assertLess(datetime.now(UTC), lease, "máquina lenta: o prazo venceu antes da prova")
        self.assertIn("ainda RUNNING no par", out)
        self.assertEqual((self.outbox(), self.executions()), ([("PENDING", 2)], ["inicio"]))

        # Vencido o prazo, o mesmo pedido termina. Pelo menos uma vez: a que morreu e a que valeu.
        time.sleep(max(0.0, (lease - datetime.now(UTC)).total_seconds()) + 0.1)
        self.assert_result(self.b.ryx("node", "sync", "--apply"))
        self.assertEqual(self.outbox(), [("SUCCEEDED", 3)])
        self.assertEqual(self.executions(), ["inicio", "inicio", "fim"])
        (task,) = self.tasks()
        self.assertEqual((task["state"], task["attempts"]), ("SUCCEEDED", 2))
        self.assertIn("nada pendente", self.b.ryx("node", "sync", "--apply"))
        self.assertEqual(self.executions(), ["inicio", "inicio", "fim"])

    def test_passos_9_e_10_cabo_solto_no_meio_da_tarefa(self):
        # Sem aviso na conexão, B só desiste no prazo de 30 s da chamada: é o teste mais demorado.
        self.pair_and_grant()
        hold, sender = self.hold_a_task()
        self.a.net("down")
        hold.unlink()
        # A termina sozinho, e a resposta não tem por onde voltar.
        wait_for(lambda: self.tasks()[0]["state"] == "SUCCEEDED", "A terminar sem rede")
        self.assertIsNone(sender.poll(), "B não podia ter resposta com o cabo solto")
        out = self.b.finish(sender)
        self.assertIn("PENDING", out)
        self.assertIn(f"não respondeu em {ssh.CALL_TIMEOUT_S}s", out)
        self.assertEqual(self.outbox(), [("PENDING", 1)])
        self.assertIn("OFFLINE", self.b.ryx("node", "check", self.peer_a, code=1))

        self.a.net("up")
        self.assert_result(self.b.ryx("node", "sync", "--apply"))
        self.assertEqual(self.outbox(), [("SUCCEEDED", 2)])
        # O mesmo pedido chegou duas vezes e rodou uma.
        self.assertEqual(self.executions(), ["inicio", "fim"])
        (task,) = self.tasks()
        self.assertEqual(task["attempts"], 1)
        self.assertIn("ONLINE", self.b.ryx("node", "check", self.peer_a))

    def test_passo_11_tarefa_incompativel_e_rejeitada(self):
        # Os tipos embutidos servem em qualquer nó; a exigência que A não cumpre vem do gancho.
        self.pair_and_grant()
        demand = write(self.hook / "exigir", "")
        out = self.b.ryx(*self.submit, code=1)
        self.assertRegex(out, re.compile(r"este nó não aceita agora: teste\.ausente está"))
        # Recusa definitiva: não fica pendente, não entra na fila de A e não roda.
        self.assertEqual(self.outbox(), [("FAILED", 1)])
        self.assertEqual((self.executions(), self.tasks()), ([], []))
        self.assertIn("nada pendente", self.b.ryx("node", "sync", "--apply"))
        demand.unlink()
        self.assert_result(self.b.ryx(*self.submit))

    def test_passo_12_par_revogado_nao_reconecta(self):
        self.pair_and_grant()
        self.assert_result(self.b.ryx(*self.submit))
        authorized = access.authorized_keys_path(self.a.home)
        line = authorized.read_text(encoding="utf-8")
        # B fora do ar não recebe o aviso de saída e segue com A na lista: é quem vai insistir.
        self.a.net("down")
        self.assertIn(
            "ele não respondeu ao aviso", self.a.ryx("node", "revoke", self.peer_b, "--apply")
        )
        self.a.net("up")
        self.assertIn(f"{self.peer_b} REVOKED", self.a.ryx("node", "list"))
        # A chave não abre mais conexão, nem depois de o sshd de A reiniciar.
        for _ in range(2):
            out = self.b.ryx("node", "check", self.peer_a, code=1)
            self.assertIn("Permission denied", out)
            self.a.power_off()
            self.a.power_on()
        self.assertIn("PENDING", self.b.ryx(*self.submit))
        # Alguém devolve a linha à mão: o sshd aceita, e o ryx de A recusa assim mesmo.
        write(authorized, line)
        self.assertIn("par não autorizado", self.b.ryx("node", "check", self.peer_a, code=1))
        self.b.ryx("node", "sync", "--apply")
        self.assertEqual(self.outbox(), [("SUCCEEDED", 1), ("PENDING", 2)])
        self.assertEqual(self.executions(), ["inicio", "fim"])
        self.assertEqual(len(self.tasks()), 1)
        # E A também não chama mais B.
        self.assertIn("não autorizado", self.a.ryx("node", "call", self.peer_b, "ping", code=1))


if __name__ == "__main__":
    unittest.main()
