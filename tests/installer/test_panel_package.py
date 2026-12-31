"""Os arquivos do painel entram no pacote que o pip instala, fora da árvore do código."""

from __future__ import annotations

import fnmatch
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from tests.helpers import REPO

STATIC = REPO / "src" / "ryx" / "static"
CHECK = """
import pathlib, sys, ryx
from ryx.dashboard.panel import load_assets
from ryx.dashboard.service.wallpaper import DEFAULT_BACKGROUND
assert pathlib.Path(ryx.__file__).is_relative_to(sys.argv[1]), ryx.__file__
files = {body for body, _ in load_assets().values()}  # a página responde em dois endereços
print(sum(map(len, files)) + DEFAULT_BACKGROUND.stat().st_size)
"""


class PanelPackageTest(unittest.TestCase):
    def test_pyproject_declara_todo_arquivo_estatico(self):
        data = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
        patterns = data["tool"]["setuptools"]["package-data"]["ryx"]
        for file in STATIC.iterdir():
            name = f"static/{file.name}"
            self.assertTrue(any(fnmatch.fnmatch(name, p) for p in patterns), name)

    @unittest.skipUnless(
        importlib.util.find_spec("setuptools"),
        "sem setuptools; a instalação inteira é conferida por install.sh e verify-install.sh no CI",
    )
    def test_pacote_montado_traz_o_painel(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "fonte", Path(tmp) / "destino"
            shutil.copytree(
                REPO / "src", source / "src", ignore=shutil.ignore_patterns("*.egg-info")
            )
            for name in ("pyproject.toml", "README.md"):
                shutil.copy(REPO / name, source / name)
            build = "from setuptools import setup; setup()"
            subprocess.run(  # noqa: S603
                [sys.executable, "-c", build, "-q", "build_py", "--build-lib", str(target)],
                cwd=source,
                check=True,
                capture_output=True,
                timeout=180,
            )
            env = {k: v for k, v in os.environ.items() if not k.startswith("RYX_")}
            done = subprocess.run(  # noqa: S603
                [sys.executable, "-P", "-c", CHECK, str(target)],
                env={**env, "PYTHONPATH": str(target)},
                cwd=tmp,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(int(done.stdout), sum(f.stat().st_size for f in STATIC.iterdir()))


if __name__ == "__main__":
    unittest.main()
