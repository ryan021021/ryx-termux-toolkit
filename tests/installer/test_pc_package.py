"""O pacote do computador: um arquivo que abre sozinho, igual a cada montagem."""

from __future__ import annotations

import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests.helpers import REPO

SCRIPT = REPO / "scripts" / "montar_pc.py"


def load():
    spec = importlib.util.spec_from_file_location("montar_pc", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(shutil.which("git") and (REPO / ".git").exists(), "sem o repositório git")
class PcPackageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load()
        cls.body = cls.tool.build()

    def test_mesmo_commit_mesmo_pacote(self):
        self.assertEqual(self.body, self.tool.build())

    def test_so_leva_o_programa(self):
        with zipfile.ZipFile(io.BytesIO(self.body)) as archive:
            names = {name.removeprefix("kraken-pc/") for name in archive.namelist()}
            self.assertEqual(names, {"kraken-pc.pyzw", "Kraken.cmd", "kraken.sh", "LICENSE"})
            self.assertIn(b"\r\n", archive.read("kraken-pc/Kraken.cmd"))
            inside = zipfile.ZipFile(io.BytesIO(archive.read("kraken-pc/kraken-pc.pyzw")))
        extra = [n for n in inside.namelist() if not n.startswith("ryx/") and n != "__main__.py"]
        self.assertEqual(extra, [])

    def test_roda_de_dentro_do_arquivo(self):
        with tempfile.TemporaryDirectory() as tmp:
            zipfile.ZipFile(io.BytesIO(self.body)).extractall(tmp)
            program = Path(tmp) / "kraken-pc" / "kraken-pc.pyzw"
            env = {**os.environ, "RYX_HOME": tmp, "HOME": tmp, "PYTHONIOENCODING": "utf-8"}
            env.pop("PYTHONPATH", None)
            done = subprocess.run(  # noqa: S603
                [sys.executable, str(program), "remote", "list"],
                env=env, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
            )  # fmt: skip
        if "tkinter" in done.stderr or "libtk" in done.stderr:
            self.skipTest("este Python não tem tkinter")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("nenhum celular ainda", done.stdout)


if __name__ == "__main__":
    unittest.main()
