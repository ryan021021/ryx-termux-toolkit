#!/usr/bin/env python3
"""Testa o mesh entre DOIS aparelhos de verdade, no mesmo Wi-Fi: passos 5 a 12 do MVP (MESH1).

    python scripts/testar-mesh-em-casa.py recebe   # no celular (Termux)
    python scripts/testar-mesh-em-casa.py envia    # no outro: segundo Termux, Linux ou WSL

Rode os dois ao mesmo tempo e siga a tela; as pausas têm número. No Windows puro não funciona: use
o WSL. Só o celular abre porta, então o outro lado pode estar atrás do NAT do WSL.

Não toca no seu ~/.ssh, na sua config do ryx nem no seu sshd: chaves, pares e um sshd só com chave
(porta 8023) vivem numa pasta temporária, apagada no fim. Só o relatório fica, em ~/ryx-verificacao.
Um gancho no lado que recebe segura a tarefa no meio (passo 9) e cria a exigência do passo 11.
Saída: 0 = tudo passou; 1 = algum passo falhou; 2 = não deu para começar.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from ryx.core.paths import resolve_paths  # noqa: E402
from ryx.network import access, mesh_tasks, pairing, ssh  # noqa: E402
from ryx.network.errors import MeshError  # noqa: E402
from ryx.network.identity import load_identity, parse_public_key  # noqa: E402
from ryx.network.mesh_tasks import open_queue  # noqa: E402

CARD = "RYX1"
FIELDS = {
    "envia": {"lado", "id", "chave"},
    "recebe": {"lado", "id", "chave", "host", "porta", "usuario", "sshd", "sha256"},
}
COMMAND_S = 60
HOLD_S = 600  # quanto a pessoa tem para desligar o Wi-Fi com a tarefa parada no meio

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
        time.sleep(0.05)
    result = real.execute(root, args)
    note("fim")
    return result

needs = real.needs
if (here / "exigir").exists():
    needs = replace(needs, capabilities=("teste.ausente",))
taskqueue.KINDS["checksum"] = replace(
    real, execute=execute, max_runtime_seconds={HOLD_S}, needs=needs
)
"""


class Failed(Exception):
    """Uma conferência não bateu."""


class NotReady(Exception):
    """O teste não tem como começar."""


# ---- cartão: o que um aparelho conta ao outro ----------------------------------------------------


def make_card(data: dict[str, object]) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()
    return f"{CARD}.{raw}.{hashlib.sha256(raw.encode()).hexdigest()[:8]}"


def read_card(text: str, side: str) -> dict[str, object]:
    """Lê o cartão colado. A soma só pega erro de cópia; quem prova é a impressão digital."""
    parts = re.sub(r"\s", "", text).split(".")
    if len(parts) != 3 or parts[0] != CARD:
        raise ValueError("isto não é um cartão do teste; copie a linha inteira, desde RYX1")
    if hashlib.sha256(parts[1].encode()).hexdigest()[:8] != parts[2]:
        raise ValueError("o cartão chegou cortado ou alterado; copie de novo")
    try:
        data = json.loads(base64.urlsafe_b64decode(parts[1]))
    except ValueError as exc:
        raise ValueError("cartão ilegível") from exc
    if not isinstance(data, dict) or data.get("lado") != side:
        raise ValueError(f"este cartão não é do aparelho que {side}")
    if set(data) != FIELDS[side]:
        raise ValueError("cartão de outra versão do teste; use o mesmo commit nos dois")
    for name, value in data.items():
        if not isinstance(value, int if name == "porta" else str):
            raise ValueError("cartão ilegível")
    return data


# ---- rede ----------------------------------------------------------------------------------------


def source_ip(target: str) -> str | None:
    """IP com que este aparelho falaria com `target`. Não manda nada pela rede."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect((target, 9))
        except OSError:
            return None
        return probe.getsockname()[0]


def on_network(ip: str) -> bool:
    """Falso com o Wi-Fi desligado, inclusive se os dados móveis assumirem."""
    net, last = ip.rsplit(".", 1)
    return source_ip(f"{net}.{2 if last == '1' else 1}") == ip


def wait_for(condition, seconds: float, what: str) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise Failed(f"passou o prazo de {seconds:.0f}s esperando {what}")
        time.sleep(0.2)


# ---- o teste -------------------------------------------------------------------------------------


class Side:
    def __init__(self, name: str, root: Path, report: Path) -> None:
        self.name, self.root, self.report = name, root, report
        self.home, self.hook = root / "home", root / "gancho"
        self.home.mkdir(mode=0o700)
        self.hook.mkdir()
        mine = {"HOME": str(self.home), "RYX_HOME": str(root / "ryx")}
        self.paths = resolve_paths(mine)
        path = str(SRC)
        if name == "recebe":
            (self.hook / "sitecustomize.py").write_text(HOOK, encoding="utf-8")
            path = f"{self.hook}:{SRC}"
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("RYX_", "XDG_", "SSH_"))}
        self.env = {**clean, **mine, "PYTHONPATH": path, "PYTHONIOENCODING": "utf-8"}
        self.other: dict[str, object] = {}
        self.sshd: subprocess.Popen | None = None
        self.step = "5"
        self.said: list[str] = []

    # ---- conversa com a pessoa

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def note(self, text: str) -> None:
        self.say(text)
        with self.report.open("a", encoding="utf-8") as out:
            out.write(text + "\n")

    def ask(self, text: str) -> str:
        print(f"\n>>> {text} ", end="", flush=True)
        line = sys.stdin.readline()
        if not line:
            raise Failed("a entrada fechou antes do fim")
        return line.strip()

    def passed(self, step: str, what: str, following: str = "") -> None:
        self.note(f"RESULTADO MESH1-{step} ({self.name}): PASS {what}")
        self.step = following

    # ---- conferências

    def check(self, ok: bool, what: str) -> None:
        if not ok:
            last = f"\n  última saída: {self.said[-1]}" if self.said else ""
            raise Failed(what + last)

    def ryx(self, *args: str, code: int | None = 0) -> str:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-P", "-m", "ryx", *args],
            env=self.env, cwd=self.home, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, encoding="utf-8", timeout=COMMAND_S, check=False,
        )  # fmt: skip
        self.said.append(done.stdout.strip())
        what = f"ryx {' '.join(args[:2])} saiu com {done.returncode}, esperado {code}"
        self.check(code is None or done.returncode == code, what)
        return done.stdout

    def identity(self) -> dict[str, object]:
        self.ryx("node", "init", "--apply")
        me = load_identity(self.paths)
        self.check(me is not None, "a identidade foi criada")
        self.fingerprint = me.key.fingerprint
        return {"lado": self.name, "id": me.node_id, "chave": me.key.line}

    def meet(self, card: str, extra=lambda other: []) -> None:
        """Troca de cartões. A chave só vale depois de conferida na TELA do outro aparelho."""
        side = "envia" if self.name == "recebe" else "recebe"
        self.say("\nMande este cartão ao outro aparelho (mensagem, e-mail; não tem segredo):\n")
        self.say(card)
        while True:
            try:
                self.other = read_card(
                    self.ask("Cole aqui o cartão do outro e aperte Enter:"), side
                )
                theirs = parse_public_key(str(self.other["chave"])).fingerprint
                break
            except (ValueError, MeshError) as exc:
                self.say(f"  {exc}")
        self.say(f"\nImpressão digital DESTE aparelho: {self.fingerprint}")
        typed = self.ask("Digite os 6 últimos caracteres da impressão que está na TELA do outro:")
        if typed != theirs[-6:]:
            raise Failed(
                "a impressão digital não confere com a do cartão: nada foi pareado. "
                "Rode de novo; se repetir, alguém pode ter trocado o cartão no caminho"
            )
        peer = str(self.other["id"])
        self.ryx(
            "node", "pair", peer, "outro", "--pubkey", str(self.other["chave"]),
            "--fingerprint", theirs, *extra(self.other), "--apply", "--yes",
        )  # fmt: skip
        self.peer = peer

    def close(self) -> None:
        if self.sshd is not None and self.sshd.poll() is None:
            try:
                os.killpg(self.sshd.pid, signal.SIGTERM)
                self.sshd.wait(5)
            except ProcessLookupError:
                pass
            except subprocess.TimeoutExpired:
                os.killpg(self.sshd.pid, signal.SIGKILL)
                self.sshd.wait()


class Receiver(Side):
    def start_sshd(self, ip: str, port: int) -> str:
        key = self.root / "chave-do-sshd"
        subprocess.run(  # noqa: S603
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)],  # noqa: S607
            check=True, timeout=30, stdin=subprocess.DEVNULL,
        )  # fmt: skip
        config, self.log = self.root / "sshd_config", self.root / "sshd.log"
        config.write_text(
            f"Port {port}\nListenAddress {ip}\nHostKey {key}\nPidFile none\n"
            f"AuthorizedKeysFile {self.home}/.ssh/authorized_keys\nStrictModes no\n"
            "PubkeyAuthentication yes\nPasswordAuthentication no\n"
            "KbdInteractiveAuthentication no\nPermitRootLogin prohibit-password\n"
            # Sessão cujo par sumiu (o Wi-Fi que caiu) termina sozinha.
            "ClientAliveInterval 5\nClientAliveCountMax 2\nLogLevel VERBOSE\n",
            encoding="utf-8",
        )
        self.listen()
        return parse_public_key(key.with_suffix(".pub").read_text(encoding="utf-8")).line

    def listen(self) -> None:
        before = len(self.sshd_log())
        with self.log.open("ab") as log:
            self.sshd = subprocess.Popen(  # noqa: S603
                [find_sshd(), "-D", "-e", "-f", str(self.root / "sshd_config")],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
            )  # fmt: skip

        def up() -> bool:
            return "Server listening" in self.sshd_log()[before:] or self.sshd.poll() is not None

        wait_for(up, 15, "o sshd do teste subir")
        if self.sshd.poll() is not None:
            raise NotReady(f"o sshd do teste não subiu: {self.sshd_log().strip()[-400:]}")

    def sshd_log(self) -> str:
        if not self.log.exists():
            return ""
        return self.log.read_text(encoding="utf-8", errors="replace")

    def executions(self) -> list[str]:
        log = self.hook / "execucoes"
        return log.read_text(encoding="utf-8").split() if log.exists() else []

    def tasks(self) -> list[dict]:
        return open_queue(self.paths).list_tasks()

    def run(self, ip: str, port: int) -> None:
        content = f"[core]\n# teste {secrets.token_hex(8)}\n".encode()
        self.paths.config_dir.mkdir(parents=True, exist_ok=True)
        (self.paths.config_dir / "config.toml").write_bytes(content)
        card = self.identity()
        card |= {"host": ip, "porta": port, "usuario": getpass.getuser()}
        card |= {"sshd": self.start_sshd(ip, port), "sha256": hashlib.sha256(content).hexdigest()}
        self.meet(make_card(card))
        self.passed("5", "o outro aparelho foi autorizado", "6")

        self.ask("Quando o OUTRO mostrar PAUSA 1, aperte Enter aqui:")
        self.check("Accepted publickey" in self.sshd_log(), "o outro aparelho chegou pela rede")
        self.check(not self.tasks() and not self.executions(), "sem liberação, nada roda")
        self.passed("6", "o outro entrou com a chave dele e nada rodou sem liberação", "7")
        self.ryx("node", "grant", self.peer, "checksum", "--apply", "--yes")
        self.say("Liberado. Aperte Enter no OUTRO.")

        self.ask("Quando o OUTRO mostrar PAUSA 2, aperte Enter aqui:")
        states = [(t["state"], t["origin"]["peer"]) for t in self.tasks()]
        self.check(states == [("SUCCEEDED", self.peer)], f"uma tarefa do par terminou ({states})")
        self.check(self.executions() == ["inicio", "fim"], "a tarefa rodou uma vez")
        self.passed("7", "a tarefa chegou pela rede e rodou aqui", "9")

        (self.hook / "execucoes").unlink()
        hold = self.hook / "travar"
        hold.touch()
        self.say("Aperte Enter no OUTRO. Aqui, só espere a tarefa chegar...")
        wait_for(self.executions, 300, "a tarefa do outro aparelho")
        self.ask("Tarefa no meio. DESLIGUE O WI-FI deste aparelho agora e aperte Enter:")
        while on_network(ip):
            self.ask("O Wi-Fi ainda está ligado. Desligue e aperte Enter:")
        hold.unlink()
        wait_for(lambda: "fim" in self.executions(), 30, "a tarefa terminar sem rede")
        wait_for(lambda: self.tasks()[-1]["state"] == "SUCCEEDED", 10, "o resultado ser guardado")
        self.passed("9", "sem rede, a tarefa terminou e o resultado ficou guardado", "10")
        self.ask("Quando o OUTRO mostrar PAUSA 3, RELIGUE O WI-FI e aperte Enter aqui:")
        try:
            wait_for(lambda: on_network(ip), 60, "o Wi-Fi voltar")
        except Failed:
            raise Failed(
                f"o aparelho não voltou com o IP {ip}; se o roteador deu outro, reserve o IP "
                "dele no roteador e rode de novo"
            ) from None
        # O Android pode encerrar sockets presos ao IP que sumiu: o sshd do teste sobe de novo.
        self.close()
        self.listen()
        self.say("Rede de volta. Aperte Enter no OUTRO.")

        self.ask("Quando o OUTRO mostrar PAUSA 4, aperte Enter aqui:")
        self.check(self.executions() == ["inicio", "fim"], "o reenvio não rodou a tarefa de novo")
        last = self.tasks()[-1]
        self.check(last["attempts"] == 1, "a tarefa tem uma execução só")
        self.passed("10", "o pedido voltou e a tarefa não rodou em dobro", "11")
        total = len(self.tasks())
        demand = self.hook / "exigir"
        demand.touch()
        self.say("Aperte Enter no OUTRO.")

        self.ask("Quando o OUTRO mostrar PAUSA 5, aperte Enter aqui:")
        demand.unlink()
        self.check(len(self.tasks()) == total, "a tarefa incompatível não entrou na fila")
        self.passed("11", "tarefa que este aparelho não pode rodar foi recusada", "12")
        self.ryx("node", "revoke", self.peer, "--apply")
        self.say("O outro foi revogado. Aperte Enter no OUTRO.")

        self.ask("Quando o OUTRO mostrar FIM, aperte Enter aqui:")
        self.check(len(self.tasks()) == total, "o par revogado não deixou tarefa")
        self.check(pairing.load_peers(self.paths)[self.peer]["state"] == "REVOKED", "par revogado")
        self.passed("12", "o par revogado não entrou")


class Sender(Side):
    def submit(self, code: int = 0) -> str:
        return self.ryx(
            "node", "submit", self.peer, "checksum", "config.toml", "--apply", code=code
        )

    def outbox(self) -> str:
        return mesh_tasks.load_outbox(self.paths)[-1]["state"]

    def right_result(self, out: str) -> bool:
        return self.outbox() == "SUCCEEDED" and f"sha256: {self.other['sha256']}" in out

    def shell_attempt(self) -> str:
        """Pede um comando qualquer com a chave do par: tem de cair no RPC, nunca num shell."""
        argv = ssh.ssh_argv(
            self.paths, pairing.load_peers(self.paths)[self.peer]["endpoint"], self.peer
        )
        done = subprocess.run(  # noqa: S603
            [*argv[:-1], "echo ABRIU-SHELL"],
            input="x\n", capture_output=True, encoding="utf-8", timeout=COMMAND_S, check=False,
        )  # fmt: skip
        self.said.append((done.stdout + done.stderr).strip())
        return done.stdout

    def run(self) -> None:
        def address(other: dict[str, object]) -> list[str]:
            return [
                "--host", str(other["host"]), "--port", str(other["porta"]),
                "--user", str(other["usuario"]), "--host-key", str(other["sshd"]),
            ]  # fmt: skip

        self.meet(make_card(self.identity()), address)
        self.ask("Quando o OUTRO disser que pareou (MESH1-5), aperte Enter aqui:")
        out = self.ryx("node", "check", self.peer, code=None)
        self.check(
            "ONLINE" in out,
            "não alcancei o outro aparelho. Confira se os dois estão no mesmo Wi-Fi e se o "
            "roteador não isola os aparelhos (rede de convidados costuma isolar)",
        )
        self.passed("5", "pareado e respondendo pela rede", "6")
        status = self.ryx("node", "call", self.peer, "status")
        self.check(f"node_id: {self.peer}" in status, "quem respondeu é o par certo")
        self.check("não liberada" in self.submit(code=1), "sem liberação, a tarefa é recusada")
        reply = self.shell_attempt()
        self.check('"ok": false' in reply and "ABRIU-SHELL" not in reply, "a chave não abre shell")
        self.passed("6", "identidade certa, sem tarefa liberada e sem shell", "7")

        self.ask("PAUSA 1. Aperte Enter no celular, espere 'Liberado' e aperte Enter aqui:")
        self.check(self.right_result(self.submit()), "o SHA-256 que voltou é o do arquivo de lá")
        self.passed("8", "tarefa enviada, resultado recebido e conferido", "9")

        self.ask("PAUSA 2. Aperte Enter no celular, espere ele mandar e aperte Enter aqui:")
        self.say("Pedido enviado. Olhe o CELULAR: ele vai pedir para desligar o Wi-Fi. Espere...")
        self.submit()
        self.check(self.outbox() == "PENDING", "sem resposta, o pedido fica pendente")
        self.ask("Com o Wi-Fi do celular já desligado e o MESH1-9 na tela dele, aperte Enter:")
        self.check("OFFLINE" in self.ryx("node", "check", self.peer, code=1), "o par está fora")
        self.passed("9", "rede solta no meio: pedido pendente e par OFFLINE", "10")

        self.ask("PAUSA 3. Religue o Wi-Fi do celular, espere 'Rede de volta' e aperte Enter aqui:")
        for attempt in range(6):  # o Wi-Fi que acabou de voltar pode demorar a responder
            out = self.ryx("node", "sync", "--apply")
            if self.outbox() != "PENDING":
                break
            time.sleep(attempt + 1)
        self.check(self.right_result(out), "o mesmo pedido trouxe o resultado certo")
        self.passed("10", "rede de volta: o resultado chegou", "11")

        self.ask("PAUSA 4. Aperte Enter no celular e depois aqui:")
        self.check("não aceita agora" in self.submit(code=1), "a tarefa incompatível é recusada")
        self.check(self.outbox() == "FAILED", "a recusa é definitiva")
        self.passed("11", "tarefa incompatível rejeitada", "12")

        self.ask("PAUSA 5. Aperte Enter no celular, espere 'revogado' e aperte Enter aqui:")
        out = self.ryx("node", "check", self.peer, code=1)
        self.check("Permission denied" in out, "a chave revogada não abre conexão")
        self.submit()
        self.check(self.outbox() == "PENDING", "o pedido do par revogado não é aceito")
        self.passed("12", "revogado, este aparelho não entra mais")
        self.say("\nFIM. Aperte Enter no celular para ele terminar também.")


def find_sshd() -> str | None:
    return shutil.which("sshd") or shutil.which("sshd", path="/usr/sbin:/usr/local/sbin")


def prerequisites(side: str) -> None:
    if sys.platform == "win32":
        raise NotReady("no Windows, rode este comando dentro do WSL (Ubuntu)")
    needed = ["ssh", "ssh-keygen"]
    missing = [name for name in needed if not shutil.which(name)]
    if side == "recebe" and not find_sshd():
        missing.append("sshd")
    if missing:
        raise NotReady(f"falta {', '.join(missing)}: no Termux, rode pkg install openssh")
    for path in (str(SRC), sys.executable):
        if not access.SAFE_PATH_RE.fullmatch(path):
            raise NotReady(f"mude de pasta: o mesh não aceita espaço nem acento em {path!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Testa o mesh entre dois aparelhos reais.")
    parser.add_argument("lado", choices=("recebe", "envia"), help="recebe = o celular")
    parser.add_argument("--ip", help="IP deste aparelho no Wi-Fi, se a detecção errar")
    parser.add_argument("--porta", type=int, default=8023, help="porta do sshd do teste")
    args = parser.parse_args(argv)
    home = Path.home()
    folder = home / "ryx-verificacao"
    report = folder / f"relatorio-mesh-{args.lado}.txt"
    try:
        prerequisites(args.lado)
        ip = args.ip or source_ip("192.0.2.1")
        if args.lado == "recebe" and (ip is None or not on_network(ip)):
            raise NotReady("este aparelho está sem Wi-Fi; ligue, ou informe o IP com --ip")
        folder.mkdir(exist_ok=True)
        report.write_text("", encoding="utf-8")
        tmp = tempfile.TemporaryDirectory(prefix="ryx-mesh-teste-", dir=home)
    except (NotReady, OSError) as exc:
        print(f"não comecei: {exc}", file=sys.stderr)
        return 2
    # Terminal fechado no meio também encerra o sshd e apaga as chaves.
    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: sys.exit(130))
    with tmp:
        side = (Receiver if args.lado == "recebe" else Sender)(args.lado, Path(tmp.name), report)
        side.note(f"== MESH1: dois aparelhos, lado que {args.lado}")
        side.note(f"data (UTC): {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")
        side.note(
            f"máquina: {os.uname().sysname} {os.uname().machine}; Python {sys.version.split()[0]}"
        )
        if args.lado == "recebe":
            side.say("Deixe este aparelho na tomada, com a tela ligada e o Termux aberto.")
        try:
            if isinstance(side, Receiver):
                side.run(ip, args.porta)
            else:
                side.run()
        except NotReady as exc:
            side.note(f"não comecei: {exc}")
            return 2
        except (Failed, MeshError, OSError, subprocess.SubprocessError) as exc:
            side.note(f"RESULTADO MESH1-{side.step} ({args.lado}): FAIL {exc}")
            side.say(f"\nParei aqui. Relatório: {report}")
            return 1
        except KeyboardInterrupt:
            side.note(f"RESULTADO MESH1-{side.step} ({args.lado}): NOT RUN (interrompido)")
            return 1
        finally:
            side.close()
    print(f"\nTudo passou deste lado. Relatório: {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
