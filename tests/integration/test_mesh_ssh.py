"""Mesh v1 de ponta a ponta: dois nós na mesma máquina, um sshd de teste em 127.0.0.1.

Isto prova o caminho do OpenSSH (comando forçado, chave de host fixada, revogação) no Linux e
no macOS. Não conta como teste em aparelho real (A15): lá o sshd é o do Termux.

Pula se não houver ssh, sshd e ssh-keygen, ou se o sshd não subir (o motivo vai na mensagem).
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from ryx.core.paths import mesh_files, resolve_paths
from ryx.core.state import save_state
from ryx.desktop import remote
from ryx.network import access, mesh_tasks, pairing, panel_app, ssh, wire
from ryx.network.errors import LinkError, MeshError
from ryx.network.identity import create_identity, parse_public_key
from ryx.network.mesh_tasks import open_queue
from tests.helpers import REPO

SSHD_CANDIDATES = ("/usr/sbin/sshd", "/usr/local/sbin/sshd", "/opt/homebrew/sbin/sshd")
START_TIMEOUT_S = 10.0


def _sshd() -> str | None:
    found = shutil.which("sshd")
    candidates = [found] if found else []
    candidates += [c for c in SSHD_CANDIDATES if os.path.isfile(c)]
    return candidates[0] if candidates else None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _keygen(path: Path) -> None:
    subprocess.run(  # noqa: S603
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)],  # noqa: S607
        check=True,
        capture_output=True,
        timeout=30,
    )


class _Hello(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.sendall(b"oi")


class SshBase(unittest.TestCase):
    """O nó A recebe (sshd + authorized_keys gerenciado); o nó B chama `ryx node call`."""

    rpc_path = str(REPO / "src")  # PYTHONPATH do comando forçado no nó A

    def setUp(self):
        sshd = _sshd()
        if not (sshd and shutil.which("ssh") and shutil.which("ssh-keygen")):
            self.skipTest("ssh, sshd ou ssh-keygen ausente")
        self.user = getpass.getuser()
        if not pairing.USER_RE.match(self.user):
            self.skipTest(f"usuário fora do formato aceito pelo mesh: {self.user!r}")
        tmp = tempfile.TemporaryDirectory(prefix="ryx-mesh-")
        self.addCleanup(tmp.cleanup)
        # O sshd recusa caminhos com link simbólico em alguns sistemas (macOS: /var → /private).
        self.root = Path(os.path.realpath(tmp.name))
        self.env_a = {"HOME": str(self.root / "a"), "RYX_HOME": str(self.root / "a" / "ryx")}
        self.env_b = {"HOME": str(self.root / "b"), "RYX_HOME": str(self.root / "b" / "ryx")}
        self.paths_a = resolve_paths(self.env_a)
        self.paths_b = resolve_paths(self.env_b)
        self.node_a = create_identity(self.paths_a)
        self.node_b = create_identity(self.paths_b)
        self.command = access.forced_command(
            {"RYX_HOME": self.env_a["RYX_HOME"], "PYTHONPATH": self.rpc_path}
        )
        self.host_key = self.root / "host_ed25519"
        _keygen(self.host_key)
        self.port = _free_port()
        self._pair_a_accepts_b()
        self._pair_b_calls_a(self.host_key.with_suffix(".pub").read_text(encoding="utf-8"))
        self._start_sshd(sshd)

    def _pair_a_accepts_b(self):
        key = self.node_b.key
        plan = pairing.plan_pair(self.paths_a, self.node_b.node_id, "b", key.line, key.fingerprint)
        pairing.apply_pair(self.paths_a, self.paths_a.home, plan, self.command)

    def _pair_b_calls_a(self, host_key: str):
        key = self.node_a.key
        endpoint = pairing.make_endpoint("127.0.0.1", self.port, self.user, host_key)
        plan = pairing.plan_pair(
            self.paths_b, self.node_a.node_id, "a", key.line, key.fingerprint, endpoint
        )
        pairing.apply_pair(self.paths_b, self.paths_b.home, plan, self.command)

    def _start_sshd(self, sshd: str):
        config = self.root / "sshd_config"
        authorized = access.authorized_keys_path(self.paths_a.home)
        config.write_text(
            "\n".join(
                [
                    f"Port {self.port}",
                    "ListenAddress 127.0.0.1",
                    f"HostKey {self.host_key}",
                    f"PidFile {self.root / 'sshd.pid'}",
                    f"AuthorizedKeysFile {authorized}",
                    "StrictModes no",
                    "PubkeyAuthentication yes",
                    "PasswordAuthentication no",
                    "KbdInteractiveAuthentication no",
                    "PermitRootLogin prohibit-password",
                    "LogLevel VERBOSE",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        log = (self.root / "sshd.log").open("wb")
        self.addCleanup(log.close)
        proc = subprocess.Popen(  # noqa: S603
            [sshd, "-D", "-e", "-f", str(config)], stdout=log, stderr=subprocess.STDOUT
        )
        self.proc = proc
        self.addCleanup(self._stop, proc)
        deadline = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.05)
        log.flush()
        detail = (self.root / "sshd.log").read_text(encoding="utf-8", errors="replace")
        self.skipTest(f"sshd de teste não subiu: {detail.strip()[-300:]}")

    @staticmethod
    def _stop(proc: subprocess.Popen) -> None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

    def _raw(self, payload: str, remote: str = "ryx-rpc") -> subprocess.CompletedProcess[str]:
        """ssh direto com a chave do B, para mandar o que um par hostil mandaria."""
        endpoint = pairing.load_peers(self.paths_b)[self.node_a.node_id]["endpoint"]
        argv = ssh.ssh_argv(self.paths_b, endpoint, self.node_a.node_id)[:-1] + [remote]
        return subprocess.run(  # noqa: S603
            argv, input=payload, capture_output=True, text=True, timeout=30, check=False
        )

    def _message(self, kind: str = "ping") -> str:
        return json.dumps(wire.new_message(kind))

    def _sshd_log(self) -> str:
        return (self.root / "sshd.log").read_text(encoding="utf-8", errors="replace")


class MeshSshTest(SshBase):
    def test_ping_e_status_pelo_ssh(self):
        reply = ssh.call(self.paths_b, self.node_a.node_id, "ping")
        self.assertTrue(reply["ok"], (reply, self._sshd_log()))
        self.assertEqual(reply["result"], {"pong": True})
        status = ssh.call(self.paths_b, self.node_a.node_id, "status")
        self.assertEqual(status["result"]["node_id"], self.node_a.node_id)

    def test_comando_pedido_pelo_par_e_ignorado(self):
        # M4: o par pede um shell; o sshd roda o comando forçado, que lê JSON e recusa.
        done = self._raw("", remote="id; echo invadido")
        reply = json.loads(done.stdout)
        self.assertFalse(reply["ok"])
        self.assertIn("JSON", reply["error"])
        self.assertNotIn("uid=", done.stdout)
        self.assertNotIn("invadido", done.stdout)

    def test_replay_pelo_ssh_e_recusado(self):
        # M3: a mesma mensagem duas vezes; a segunda volta como replay.
        message = self._message("status")
        first = json.loads(self._raw(message).stdout)
        second = json.loads(self._raw(message).stdout)
        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertIn("replay", second["error"])

    def test_tipo_fora_da_lista_e_recusado(self):
        # M5: esquema fechado; "exec" não existe.
        payload = json.loads(self._message())
        payload["type"] = "exec"
        reply = json.loads(self._raw(json.dumps(payload)).stdout)
        self.assertFalse(reply["ok"])
        self.assertIn("não permitido", reply["error"])

    def test_revogado_nao_entra_nem_com_a_linha_de_volta(self):
        # M2: revogar tira a linha (o ssh nem autentica)...
        pairing.revoke(self.paths_a, self.paths_a.home, self.node_b.node_id, self.command)
        with self.assertRaisesRegex(MeshError, "sem resposta válida"):
            ssh.call(self.paths_b, self.node_a.node_id, "ping")
        # ...e, se alguém devolver a linha à mão, o RPC ainda recusa o par revogado.
        line = access.authorized_line(self.node_b.node_id, self.node_b.key, self.command)
        access.save_text_private(access.authorized_keys_path(self.paths_a.home), line + "\n")
        reply = json.loads(self._raw(self._message()).stdout)
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "par não autorizado")

    def test_tarefa_remota_pelo_ssh(self):
        # Sem liberação o par recusa; liberado, roda e devolve o hash do arquivo do nó A.
        content = b"[core]\n"
        self.paths_a.config_dir.mkdir(parents=True, exist_ok=True)
        (self.paths_a.config_dir / "config.toml").write_bytes(content)
        peer, args = self.node_a.node_id, {"path": "config.toml"}
        refused, _ = mesh_tasks.deliver(
            self.paths_b, mesh_tasks.enqueue(self.paths_b, peer, "checksum", args)
        )
        self.assertEqual(refused["state"], "FAILED", (refused, self._sshd_log()))
        self.assertIn("não liberada", refused["error"])
        mesh_tasks.grant(self.paths_a, self.node_b.node_id, "checksum")
        key = mesh_tasks.enqueue(self.paths_b, peer, "checksum", args)
        done, _ = mesh_tasks.deliver(self.paths_b, key)
        self.assertEqual(done["state"], "SUCCEEDED", done)
        self.assertEqual(done["result"]["sha256"], hashlib.sha256(content).hexdigest())
        # A mesma chave de novo (resposta perdida): devolve o registro, sem segunda tarefa.
        body = {"key": key, "kind": "checksum", "args": args}
        again = ssh.call(self.paths_b, peer, "submit", body=body)
        self.assertEqual(again["result"]["result"], done["result"])
        self.assertEqual(len(open_queue(self.paths_a).list_tasks()), 1)
        found = ssh.call(self.paths_b, peer, "capabilities")
        self.assertEqual(found["result"]["task_kinds"], ["checksum"])

    def test_painel_pelo_tunel_e_so_a_porta_dele(self):
        """O túnel de verdade: recusa sem permissão, abre com ela e não alcança outra porta."""
        peer = self.node_a.node_id
        with self.assertRaisesRegex(MeshError, "falta a permissão"):
            remote.Tunnel(self.paths_b, peer).open()
        with socketserver.TCPServer(("127.0.0.1", 0), _Hello) as panel_there:
            threading.Thread(target=panel_there.serve_forever, daemon=True).start()
            port = panel_there.server_address[1]
            save_state(
                panel_app.key_path(self.paths_a),
                {"version": 1, "port": port, "session": "s" * 43},
            )
            mesh_tasks.grant(self.paths_a, self.node_b.node_id, mesh_tasks.PANEL)
            pairing.reach_panel(
                self.paths_a, self.paths_a.home, self.node_b.node_id, port, self.command
            )
            tunnel = remote.Tunnel(self.paths_b, peer)
            self.addCleanup(tunnel.close)
            url = tunnel.open()
            self.assertRegex(url, rf"^http://127\.0\.0\.1:{tunnel.port}/\?token=[\w-]{{43}}$")
            self.assertEqual(self._hear(tunnel.port), b"oi")
            tunnel.close()
            self.assertFalse(tunnel.alive)
            # Outra porta do celular, com a mesma chave: o sshd fecha.
            endpoint = pairing.load_peers(self.paths_b)[peer]["endpoint"]
            here = remote.free_port()
            argv = ssh.tunnel_argv(self.paths_b, endpoint, peer, here, self.port)
            bad = subprocess.Popen(argv, stderr=subprocess.DEVNULL)  # noqa: S603
            self.addCleanup(self._stop, bad)
            self.assertEqual(self._hear(here), b"")
            # E não abre porta no celular.
            back = argv.index("-L")
            argv[back : back + 2] = ["-R", f"127.0.0.1:{remote.free_port()}:127.0.0.1:{port}"]
            done = subprocess.run(argv, capture_output=True, timeout=30, check=False)  # noqa: S603
            self.assertNotEqual(done.returncode, 0)
            panel_there.shutdown()

    @staticmethod
    def _hear(port: int) -> bytes:
        end = time.monotonic() + 15
        while True:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
                    return sock.recv(10)
            except ConnectionResetError:
                return b""
            except OSError:
                if time.monotonic() > end:
                    raise
                time.sleep(0.1)

    def _scheduler(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, **self.env_b, "PYTHONPATH": str(REPO / "src")}
        return subprocess.run(  # noqa: S603
            [sys.executable, "-m", "ryx", "scheduler", *args],
            env=env, capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip

    def test_agendador_escolhe_o_worker_pelo_ssh(self):
        # A é worker e B é pessoal: a tarefa sai de B e roda em A, só com --share e liberação.
        for paths, text in ((self.paths_a, '[worker]\nprofile = "worker"\n'), (self.paths_b, "")):
            paths.config_dir.mkdir(parents=True, exist_ok=True)
            (paths.config_dir / "config.toml").write_text(text, encoding="utf-8")
        (self.paths_b.config_dir / "nova.toml").write_text("[core]\nnada = 1\n", encoding="utf-8")
        node_a = self.node_a.node_id
        refused = self._scheduler("explain", "validate-config", "--share")
        self.assertIn("não liberou", refused.stdout, refused.stderr)
        mesh_tasks.grant(self.paths_a, self.node_b.node_id, "validate-config")
        order = json.loads(
            self._scheduler("explain", "validate-config", "--share", "--json").stdout
        )
        self.assertEqual(order["chosen"], node_a, order)
        done = self._scheduler("run", "validate-config", "nova.toml", "--share", "--apply")
        self.assertEqual(done.returncode, 0, (done.stdout, done.stderr, self._sshd_log()))
        self.assertIn(f"SUCCEEDED em a ({node_a})", done.stdout)
        self.assertIn("chave desconhecida: core.nada", done.stdout)
        self.assertEqual(len(open_queue(self.paths_a).list_tasks()), 1)
        local = self._scheduler("run", "validate-config", "nova.toml", "--apply")
        self.assertIn("SUCCEEDED em este nó", local.stdout)

    def test_sshd_fora_do_ar_guarda_o_pedido_e_entrega_depois(self):
        self.paths_a.config_dir.mkdir(parents=True, exist_ok=True)
        (self.paths_a.config_dir / "config.toml").write_text("[core]\n", encoding="utf-8")
        mesh_tasks.grant(self.paths_a, self.node_b.node_id, "checksum")
        peer = self.node_a.node_id
        self._stop(self.proc)
        key = mesh_tasks.enqueue(self.paths_b, peer, "checksum", {"path": "config.toml"})
        item, answered = mesh_tasks.deliver(self.paths_b, key)
        self.assertEqual((item["state"], answered), ("PENDING", False))
        self.assertEqual(mesh_tasks.presence(self.paths_b, peer)[0], "OFFLINE")
        self._start_sshd(_sshd())
        done = mesh_tasks.sync(self.paths_b)
        self.assertEqual([i["state"] for i in done], ["SUCCEEDED"], (done, self._sshd_log()))
        self.assertEqual(mesh_tasks.presence(self.paths_b, peer)[0], "ONLINE")

    def test_dois_pares_no_mesmo_endereco_nao_respondem_um_pelo_outro(self):
        # A3: M controla o endereço que era de A. O sshd de teste faz o papel de M.
        real = self.host_key.with_suffix(".pub").read_text(encoding="utf-8")
        other = self.root / "host_de_a"
        _keygen(other)
        self._pair_b_calls_a(other.with_suffix(".pub").read_text(encoding="utf-8"))
        _keygen(self.root / "no_m")
        key = parse_public_key((self.root / "no_m.pub").read_text(encoding="utf-8"))
        endpoint = pairing.make_endpoint("127.0.0.1", self.port, self.user, real)
        plan = pairing.plan_pair(self.paths_b, "f" * 16, "m", key.line, key.fingerprint, endpoint)
        pairing.apply_pair(self.paths_b, self.paths_b.home, plan, self.command)
        with self.assertRaisesRegex(LinkError, "sem resposta válida"):
            ssh.call(self.paths_b, self.node_a.node_id, "ping")
        self.assertTrue(ssh.call(self.paths_b, "f" * 16, "ping")["ok"])

    def test_pasta_com_espaco_e_porcentagem_no_nome(self):
        """O ssh separa por espaço e troca `%x`; o caminho tem de ir inteiro."""
        for name in ("b com espaço", "b%d"):
            home = self.root / name
            shutil.copytree(self.root / "b", home)
            paths = resolve_paths({"HOME": str(home), "RYX_HOME": str(home / "ryx")})
            with self.subTest(name=name):
                self.assertTrue(ssh.call(paths, self.node_a.node_id, "ping")["ok"])

    def test_known_hosts_antigo_continua_funcionando(self):
        files = mesh_files(self.paths_b)
        line = self.host_key.with_suffix(".pub").read_text(encoding="utf-8").strip()
        access.save_text_private(files.known_hosts, f"[127.0.0.1]:{self.port} {line}\n")
        self.assertTrue(ssh.call(self.paths_b, self.node_a.node_id, "ping")["ok"])

    def test_chave_antiga_nao_vale_pela_nova(self):
        # B1: A troca a chave de B, e a linha antiga volta ao authorized_keys.
        target = access.authorized_keys_path(self.paths_a.home)
        old = target.read_text(encoding="utf-8")
        _keygen(self.root / "nova")
        key = parse_public_key((self.root / "nova.pub").read_text(encoding="utf-8"))
        plan = pairing.plan_pair(self.paths_a, self.node_b.node_id, "b", key.line, key.fingerprint)
        pairing.apply_pair(self.paths_a, self.paths_a.home, plan, self.command)
        access.save_text_private(target, old)
        reply = json.loads(self._raw(self._message()).stdout)
        self.assertIn("pareie de novo", reply["error"])
        self.assertFalse(reply["ok"])

    def test_linha_antiga_sem_a_chave_e_recusada_ate_parear_de_novo(self):
        target = access.authorized_keys_path(self.paths_a.home)
        text = target.read_text(encoding="utf-8")
        start = text.index(" --key ")
        legacy = text[:start] + text[text.index('"', start) :]
        access.save_text_private(target, legacy)
        with self.assertRaisesRegex(LinkError, "pareie de novo"):
            ssh.call(self.paths_b, self.node_a.node_id, "ping")
        self._pair_a_accepts_b()
        self.assertTrue(ssh.call(self.paths_b, self.node_a.node_id, "ping")["ok"])

    def test_nada_do_no_volta_pelo_stderr(self):
        bad = json.loads(self._message())
        bad["ts"] = 10**400
        done = self._raw(json.dumps(bad))
        self.assertIn("janela", json.loads(done.stdout)["error"])
        self.assertNotIn(str(REPO), done.stderr)
        self.paths_a.config_dir.mkdir(parents=True, exist_ok=True)
        (self.paths_a.config_dir / "config.toml").write_text("[segredo]\nx = 1\n")
        done = self._raw(self._message())
        for text in (str(self.root), "segredo", "Traceback"):
            self.assertNotIn(text, done.stdout + done.stderr)

    def test_chave_de_host_diferente_nao_conecta(self):
        # Sem confiar na primeira conexão: host key diferente da fixada no pareamento falha.
        other = self.root / "outra_host"
        _keygen(other)
        files = mesh_files(self.paths_b)
        other_key = parse_public_key(other.with_suffix(".pub").read_text(encoding="utf-8"))
        alias = access.host_alias(self.node_a.node_id)
        access.save_text_private(files.known_hosts, f"{alias} {other_key.line}\n")
        with self.assertRaisesRegex(MeshError, "sem resposta válida"):
            ssh.call(self.paths_b, self.node_a.node_id, "ping")


if __name__ == "__main__":
    unittest.main()
