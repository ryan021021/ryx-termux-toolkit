"""Processos de verdade encerrados no meio de uma tarefa: a fila tem de continuar andando."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import IS_WINDOWS, REPO, write

# Roda a CLI de verdade; só o corpo da tarefa é trocado por um que avisa e espera.
DRIVER = '''
import sys, threading, time
from dataclasses import replace
from pathlib import Path
from ryx import cli
from ryx.work import taskqueue
from ryx.core.locks import exclusive

def slow(root, args):
    Path(sys.argv[1]).write_text("rodando")
    time.sleep(30)

def done_but_locked(root, args):
    """Termina a tarefa com a trava da fila ocupada por 1,5 s: a gravação do resultado espera."""
    def hold():
        with exclusive(root.parent / "state" / taskqueue.LOCK_NAME):
            held.set()
            time.sleep(0.3)
            Path(sys.argv[1]).write_text("esperando")
            time.sleep(1.2)
    held = threading.Event()
    threading.Thread(target=hold, daemon=True).start()
    held.wait(5)
    return kind.execute(root, args)

kind = taskqueue.KINDS["checksum"]
if sys.argv[2] == "tarefa":
    taskqueue.KINDS["checksum"] = replace(kind, execute=slow)
elif sys.argv[2] == "resultado":
    taskqueue.KINDS["checksum"] = replace(kind, execute=done_but_locked)
else:
    taskqueue.save_state = lambda *_: slow(None, None)
sys.exit(cli.main(sys.argv[3:]))
'''


@unittest.skipIf(IS_WINDOWS, "sinais POSIX")
class InterruptTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("RYX_", "XDG_"))},
            "HOME": str(self.root),
            "RYX_HOME": str(self.root / "ryx"),
            "PYTHONPATH": str(REPO / "src"),
            "PYTHONIOENCODING": "utf-8",
        }
        write(self.root / "ryx" / "config" / "a.txt", "oi")
        self.ryx("tasks", "submit", "checksum", "a.txt", "--apply")

    def ryx(self, *argv):
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-P", "-m", "ryx", *argv],
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def cut(self, number, where, *argv, prefix=()):
        """Começa o comando, espera chegar no ponto lento e manda o sinal."""
        mark = self.root / "marca"
        driver = write(self.root / "driver.py", DRIVER)
        process = subprocess.Popen(  # noqa: S603
            [*prefix, sys.executable, str(driver), str(mark), where, *argv],
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        try:
            deadline = time.monotonic() + 20
            while not mark.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(mark.exists(), "o comando não chegou ao ponto esperado")
            process.send_signal(number)
            _, err = process.communicate(timeout=20)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        return process.returncode, err

    def test_terminal_fechado_devolve_a_tarefa_e_ela_roda_depois(self):
        for number in (signal.SIGHUP, signal.SIGTERM):
            with self.subTest(sinal=number.name):
                self.setUp()
                code, err = self.cut(number, "tarefa", "tasks", "run", "--apply")
                self.assertEqual((code, err.strip()), (128 + number, "interrompido"))
                self.assertIn("QUEUED", self.ryx("tasks", "list"))
                self.ryx("tasks", "run", "--apply")
                self.assertIn("SUCCEEDED", self.ryx("tasks", "list"))

    def test_terminal_fechado_esperando_a_trava_ainda_grava_o_resultado(self):
        code, err = self.cut(signal.SIGHUP, "resultado", "tasks", "run", "--apply")
        self.assertEqual((code, err.strip()), (128 + signal.SIGHUP, "interrompido"))
        self.assertIn("SUCCEEDED", self.ryx("tasks", "list"))

    def test_sinal_9_com_a_trava_na_mao_nao_para_a_fila(self):
        argv = ("tasks", "submit", "checksum", "a.txt", "--apply")
        code, _ = self.cut(signal.SIGKILL, "trava", *argv)
        self.assertEqual(code, -signal.SIGKILL)
        self.assertTrue((self.root / "ryx" / "state" / "tasks.lock").exists())
        self.ryx(*argv)
        self.assertEqual(self.ryx("tasks", "list").count("QUEUED"), 2)

    def test_sinal_9_no_meio_da_tarefa_espera_o_prazo_sem_rodar_em_dobro(self):
        self.cut(signal.SIGKILL, "tarefa", "tasks", "run", "--apply")
        self.assertIn("RUNNING", self.ryx("tasks", "list"))
        self.assertIn("0 tarefa(s)", self.ryx("tasks", "run", "--apply"))


if __name__ == "__main__":
    unittest.main()
