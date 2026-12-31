"""Falhas de verdade no mesh e na fila: processo morto com o sinal 9 e gravação que não cabe.

Dois nós na mesma máquina, com o sshd de teste de `test_mesh_ssh`. Não conta como teste em dois
aparelhos.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from ryx.core.locks import LockBusy, exclusive
from ryx.core.paths import mesh_files
from ryx.network import mesh_tasks, pairing, ssh, wire
from ryx.network.errors import LinkError
from ryx.network.mesh_tasks import open_queue
from tests.helpers import IS_WINDOWS, REPO, write
from tests.integration.test_mesh_ssh import SshBase

WAIT_S = 20.0

# A CLI de verdade no nó que envia; só o ponto escolhido é trocado por um que avisa e espera.
SENDER = """
import sys, time
from pathlib import Path
from ryx import cli
from ryx.network import mesh_tasks

def stop(*_args):
    Path(sys.argv[1]).write_text("aqui")
    time.sleep(60)

if sys.argv[2] == "resposta":
    mesh_tasks._read_outcome = stop
else:
    mesh_tasks._save_store = stop
sys.exit(cli.main(sys.argv[3:]))
"""

# Carregado pelo Python que o sshd inicia no nó que recebe: anota cada execução, encurta o prazo
# e para no meio enquanto existir o arquivo `travar`.
RECEIVER = """
import os, time
from dataclasses import replace
from pathlib import Path
from ryx.network import wire
from ryx.work import taskqueue

wire.read_message.__defaults__ = (3.0,)
here = Path(__file__).parent
real = taskqueue.KINDS["checksum"]

def execute(root, args):
    with (here / "execucoes").open("a") as log:
        log.write(f"{os.getpid()}\\n")
    if (here / "travar").exists():
        time.sleep(60)
    return real.execute(root, args)

taskqueue.KINDS["checksum"] = replace(real, execute=execute, max_runtime_seconds=4)
"""


def wait_for(check, what: str):
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.02)
    raise AssertionError(f"não aconteceu em {WAIT_S:.0f} s: {what}")


@unittest.skipIf(IS_WINDOWS, "sinais POSIX")
class MeshFailureTest(SshBase):
    """B envia pela CLI, A executa pelo sshd."""

    def setUp(self):
        self.hook = Path(tempfile.mkdtemp(prefix="ryx-gancho-"))
        self.addCleanup(shutil.rmtree, self.hook, ignore_errors=True)
        write(self.hook / "sitecustomize.py", RECEIVER)
        self.rpc_path = f"{self.hook}:{REPO / 'src'}"
        super().setUp()
        write(self.paths_a.config_dir / "config.toml", "[core]\n")
        mesh_tasks.grant(self.paths_a, self.node_b.node_id, "checksum")
        self.env = {**os.environ, **self.env_b, "PYTHONPATH": str(REPO / "src")}
        self.submit = ("node", "submit", self.node_a.node_id, "checksum", "config.toml", "--apply")

    def executions(self) -> list[int]:
        log = self.hook / "execucoes"
        return [int(line) for line in log.read_text().split()] if log.exists() else []

    def sender(self, *argv: str) -> subprocess.Popen:
        proc = subprocess.Popen(
            argv, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True
        )
        self.addCleanup(self._reap, proc)
        return proc

    @staticmethod
    def _reap(proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            proc.kill()
        proc.communicate(timeout=WAIT_S)

    def kill_sender_at(self, where: str) -> None:
        mark = self.root / "marca"
        driver = write(self.root / "sender.py", SENDER)
        proc = self.sender(sys.executable, str(driver), str(mark), where, *self.submit)
        wait_for(lambda: mark.exists() or proc.poll() is not None, "o envio chegar ao ponto")
        self.assertTrue(mark.exists(), "o envio terminou antes do ponto esperado")
        proc.kill()
        proc.communicate(timeout=WAIT_S)
        self.assertEqual(proc.returncode, -signal.SIGKILL)

    def outbox(self) -> list[tuple[str, int]]:
        return [(i["state"], i["attempts"]) for i in mesh_tasks.load_outbox(self.paths_b)]

    def sync(self) -> list[dict]:
        return mesh_tasks.sync(self.paths_b)

    def test_coordenador_morto_entre_receber_e_gravar_a_resposta(self):
        self.kill_sender_at("resposta")
        self.assertEqual(self.outbox(), [("PENDING", 1)])
        self.assertEqual(len(self.executions()), 1)
        done = self.sync()
        self.assertEqual([i["state"] for i in done], ["SUCCEEDED"], (done, self._sshd_log()))
        self.assertEqual(self.outbox(), [("SUCCEEDED", 2)])
        self.assertEqual(len(self.executions()), 1)  # o par devolveu o registro que já tinha
        self.assertEqual(len(open_queue(self.paths_a).list_tasks()), 1)

    def test_coordenador_morto_com_a_trava_do_mesh_nao_para_o_mesh(self):
        self.kill_sender_at("trava")
        self.assertTrue(mesh_files(self.paths_b).lock.exists())
        started = time.monotonic()
        done = self.sender(sys.executable, "-m", "ryx", *self.submit)
        out, _ = done.communicate(timeout=WAIT_S)
        self.assertEqual(done.returncode, 0, out)
        self.assertIn("SUCCEEDED", out)
        self.assertLess(time.monotonic() - started, WAIT_S)

    def test_no_remoto_morto_no_meio_volta_e_termina(self):
        hold = write(self.hook / "travar", "")
        first = self.sender(sys.executable, "-m", "ryx", *self.submit)
        (pid,) = wait_for(self.executions, "a tarefa começar no nó remoto")
        os.kill(pid, signal.SIGKILL)
        first.communicate(timeout=WAIT_S)
        self.assertEqual(self.outbox(), [("PENDING", 1)])
        hold.unlink()
        # Enquanto o prazo da execução morta não vence, repetir o pedido não abre outra.
        (waiting,) = self.sync()
        if waiting["state"] == "PENDING":
            self.assertIn("RUNNING", waiting["error"])
            self.assertEqual(len(self.executions()), 1)
        time.sleep(4.1)
        (done,) = self.sync() or [waiting]
        self.assertEqual(done["state"], "SUCCEEDED", (done, self._sshd_log()))
        (task,) = open_queue(self.paths_a).list_tasks()
        # Pelo menos uma vez, não exatamente uma: a que morreu e a que terminou.
        self.assertEqual((task["attempts"], len(self.executions())), (2, 2))

    def idle(self) -> subprocess.Popen:
        endpoint = pairing.load_peers(self.paths_b)[self.node_a.node_id]["endpoint"]
        argv = ssh.ssh_argv(self.paths_b, endpoint, self.node_a.node_id)
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
        )
        self.addCleanup(self._reap, proc)
        return proc

    def slots(self) -> int:
        """Vagas ocupadas agora, vistas pela trava do kernel."""
        busy = 0
        for number in range(wire.MAX_RPC_PER_PEER):
            name = f"rpc-{self.node_b.node_id}-{number}.lock"
            try:
                with exclusive(mesh_files(self.paths_a).root / name):
                    pass
            except LockBusy:
                busy += 1
        return busy

    def test_conexoes_paradas_tem_teto_e_prazo_mesmo_depois_de_revogar(self):
        stuck = [self.idle() for _ in range(wire.MAX_RPC_PER_PEER)]
        # Só interessa se houve um momento com todas ocupadas: a mais é recusada.
        wait_for(lambda: self.slots() == wire.MAX_RPC_PER_PEER, "as vagas encherem")
        with self.assertRaisesRegex(LinkError, "conexões abertas"):
            ssh.call(self.paths_b, self.node_a.node_id, "ping")
        pairing.revoke(self.paths_a, self.paths_a.home, self.node_b.node_id, self.command)
        for proc in stuck:
            self.assertIsNotNone(wait_for(lambda p=proc: p.poll() is not None, "a conexão cair"))
            self.assertIn("não chegou inteira", proc.stdout.read())
        self.assertEqual(self.slots(), 0)


@unittest.skipIf(IS_WINDOWS, "RLIMIT_FSIZE é POSIX")
class NoSpaceTest(unittest.TestCase):
    """O kernel recusa a gravação no meio do arquivo, como num disco cheio."""

    def test_fila_fica_como_estava_e_volta_a_andar(self):
        import resource

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("RYX_", "XDG_"))},
            "HOME": str(home), "RYX_HOME": str(home / "ryx"), "PYTHONPATH": str(REPO / "src"),
            "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
        }  # fmt: skip
        write(home / "ryx" / "config" / "a.txt", "oi")

        def submit(limit: int | None = None) -> subprocess.CompletedProcess[str]:
            def shrink():
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

            return subprocess.run(
                [sys.executable, "-m", "ryx", "tasks", "submit", "checksum", "a.txt", "--apply"],
                env=env, capture_output=True, encoding="utf-8", timeout=60, check=False,
                preexec_fn=shrink if limit else None,
            )  # fmt: skip

        self.assertEqual(submit().returncode, 0)
        queue = home / "ryx" / "state" / "tasks.json"
        before = queue.read_bytes()
        failed = submit(limit=len(before) + 10)
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertNotIn("Traceback", failed.stderr)
        self.assertEqual(queue.read_bytes(), before)
        self.assertEqual({f.name for f in queue.parent.iterdir()}, {"tasks.json", "tasks.lock"})
        self.assertEqual(submit().returncode, 0)


if __name__ == "__main__":
    unittest.main()
