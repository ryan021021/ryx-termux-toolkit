"""`ryx panel` como processo de verdade: abre, atende, não sai do aparelho e desliga."""

from __future__ import annotations

import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from tests.helpers import IS_WINDOWS, REPO, write

FAKE = '#!/bin/sh\necho "$0 $*" >> "$RYX_TEST_CALLS"\necho falso\n'


class PanelProcessTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.calls = self.root / "chamadas"
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("RYX_", "XDG_"))},
            "HOME": str(self.root),
            "RYX_HOME": str(self.root / "ryx"),
            "RYX_TEST_CALLS": str(self.calls),
            "PYTHONPATH": str(REPO / "src"),
            "PYTHONIOENCODING": "utf-8",
        }
        self.config = self.root / "ryx" / "config"

    def ryx(self, *argv):
        return subprocess.run(  # noqa: S603
            [sys.executable, "-P", "-m", "ryx", *argv],
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=60,
        )

    def start(self, *argv):
        process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-P", "-m", "ryx", "panel", *argv],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        watchdog = threading.Timer(60, process.kill)
        watchdog.start()

        def stop():
            watchdog.cancel()
            process.kill()
            process.communicate(timeout=30)

        self.addCleanup(stop)
        lines = [process.stdout.readline() for _ in range(3)]
        found = re.search(r"http://127\.0\.0\.1:(\d+)(/\?token=\S+)", "".join(lines))
        self.assertIsNotNone(found, lines)
        return process, int(found[1]), found[2]

    def get(self, port, path, cookie=""):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        try:
            conn.request("GET", path, headers={"Cookie": cookie} if cookie else {})
            reply = conn.getresponse()
            return reply.status, reply.getheader("Set-Cookie"), reply.read()
        finally:
            conn.close()

    def test_mostra_o_que_a_cli_criou(self):
        write(self.config / "a.txt", "oi")
        out = self.ryx("tasks", "submit", "checksum", "a.txt", "--apply").stdout
        task_id = out.split()[1]
        process, port, entry = self.start()
        status, cookie, _ = self.get(port, entry)
        self.assertEqual(status, 303)
        status, _, body = self.get(port, "/api/state", cookie.split(";")[0])
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual([t["id"] for t in data["tasks"]["items"]], [task_id])
        doctor = json.loads(self.ryx("doctor", "--json").stdout)
        self.assertEqual(data["health"]["node_state"], doctor["node_state"])
        self.assertEqual(
            [c["name"] for c in data["health"]["checks"]], [c["name"] for c in doctor["checks"]]
        )
        self.assertIsNone(process.poll())

    @unittest.skipIf(IS_WINDOWS, "programas falsos em sh")
    def test_abrir_nao_chama_par_nem_ia(self):
        folder = self.root / "bin"
        for name in ("ssh", "claude", "llama-server"):
            os.chmod(write(folder / name, FAKE), 0o700)
        self.env["PATH"] = f"{folder}{os.pathsep}{self.env['PATH']}"
        with socket.create_server(("127.0.0.1", 0)) as model:
            model.settimeout(0.5)
            url = f"http://127.0.0.1:{model.getsockname()[1]}"
            write(
                self.config / "config.toml",
                f'[ai]\nadapter = "llama"\nllama_url = "{url}"\nclaude_max_usd = 1.0\n',
            )
            key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI" + "A" * 43
            endpoint = {"host": "127.0.0.1", "port": 9, "user": "u0", "host_key": key}
            peer = {"name": "x", "key": key, "state": "AUTHORIZED", "fingerprint": "SHA256:x"}
            peers = {"a1b2c3d4e5f60718": {**peer, "endpoint": endpoint}}
            write(
                self.root / "ryx" / "state" / "mesh" / "peers.json",
                json.dumps({"version": 1, "peers": peers}),
            )
            _, port, entry = self.start()
            cookie = self.get(port, entry)[1].split(";")[0]
            data = json.loads(self.get(port, "/api/state", cookie)[2])
            with self.assertRaises(TimeoutError):
                model.accept()
        self.assertEqual(data["mesh"]["peers"][0]["name"], "x")
        self.assertIsNone(data["mesh"]["peers"][0]["presence"])
        calls = [line.split("/")[-1] for line in self.calls.read_text().splitlines()]
        self.assertEqual(set(calls), {"ssh -V"})  # só a sonda de versão do doctor

    @unittest.skipIf(IS_WINDOWS, "sinais POSIX")
    def test_ctrl_c_e_sigterm_desligam(self):
        for number, code in ((signal.SIGINT, 130), (signal.SIGTERM, 143)):
            with self.subTest(number):
                process, port, _ = self.start()
                process.send_signal(number)
                _, err = process.communicate(timeout=30)
                self.assertEqual(process.returncode, code)
                self.assertNotIn("Traceback", err)
                with self.assertRaises(OSError):
                    socket.create_connection(("127.0.0.1", port), timeout=2).close()

    def test_endereco_e_porta_invalidos(self):
        self.assertEqual(self.ryx("panel", "--host", "0.0.0.0").returncode, 2)  # noqa: S104
        for port in ("80", "-1", "65536", "abc", "²"):
            with self.subTest(port):
                self.assertEqual(self.ryx("panel", "--port", port).returncode, 2)

    def test_porta_ocupada_e_erro_claro(self):
        with socket.create_server(("127.0.0.1", 0)) as busy:
            done = self.ryx("panel", "--port", str(busy.getsockname()[1]))
        self.assertEqual(done.returncode, 1)
        self.assertIn("não consegui abrir o painel", done.stderr)

    def test_modulo_desligado_some_da_cli(self):
        write(self.config / "modules.toml", "[modules]\npanel = false\n")
        self.assertEqual(self.ryx("panel").returncode, 2)


if __name__ == "__main__":
    unittest.main()
