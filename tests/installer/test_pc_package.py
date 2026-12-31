"""O pacote do computador: um arquivo que abre sozinho, igual a cada montagem."""

from __future__ import annotations

import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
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

    def test_aberto_por_um_clique_guarda_tudo_na_pasta_dele(self):
        with tempfile.TemporaryDirectory() as tmp:
            zipfile.ZipFile(io.BytesIO(self.body)).extractall(tmp)
            old = Path(tmp) / ".local" / "state" / "ryx" / "mesh" / "peers.json"
            old.parent.mkdir(parents=True)
            old.write_text('{"version": 99}')  # de outro ryx: não atrapalha e não é tocado
            env = {**os.environ, "HOME": tmp, "USERPROFILE": tmp, "PYTHONIOENCODING": "utf-8"}
            for name in ("RYX_HOME", "PYTHONPATH", "XDG_STATE_HOME"):
                env.pop(name, None)
            done = subprocess.run(  # noqa: S603
                [sys.executable, str(Path(tmp) / "kraken-pc" / "kraken-pc.pyzw"), "remote", "list"],
                env=env, capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
            )  # fmt: skip
            self.assertEqual(old.read_text(), '{"version": 99}')
        if "tkinter" in done.stderr or "libtk" in done.stderr:
            self.skipTest("este Python não tem tkinter")
        self.assertIn("nenhum celular ainda", done.stdout + done.stderr)


SOURCE = (REPO / "apps" / "pc" / "Kraken.cs").read_text(encoding="utf-8")


class SetupRulesTest(unittest.TestCase):
    """O que o instalador promete, lido no código: vale também onde não dá para compilar."""

    def test_so_para_o_usuario_e_sem_rede(self):
        manifest = (REPO / "apps" / "pc" / "kraken.manifest").read_text(encoding="utf-8")
        self.assertIn('level="asInvoker"', manifest)
        self.assertNotIn("Registry.LocalMachine.CreateSubKey", SOURCE)
        for word in ("WebClient", "HttpWebRequest", "Socket", "cmd.exe", "powershell", "runas"):
            self.assertNotIn(word, SOURCE)

    def test_desinstalar_so_apaga_o_que_pos(self):
        self.assertNotIn("Directory.Delete(folder, true)", SOURCE)
        self.assertEqual(SOURCE.count("Directory.Delete("), 1)
        self.assertIn('".kraken-mesh"', SOURCE)
        window = (REPO / "src/ryx/desktop/remote_window.py").read_text(encoding="utf-8")
        self.assertIn('HOME = ".kraken-mesh"', window)


@unittest.skipUnless(load().compiler(), "o compilador do instalador só existe no Windows")
class SetupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tool = load()
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.exe = cls.root / tool.SETUP
        cls.exe.write_bytes(tool.setup(tool.compiler()))
        cls.program = tool.program()

    def go(self, exe, *args):
        return subprocess.run([str(exe), *args], timeout=60, check=False).returncode  # noqa: S603

    def test_instala_atualiza_e_sai_sem_levar_o_que_nao_e_dele(self):
        folder = self.root / "com espaço e ção"
        names = {"Kraken.exe", "kraken-pc.pyzw", "LICENSE.txt"}
        self.assertEqual(self.go(self.exe, "/silencioso", f"/pasta:{folder}"), 0)
        self.assertEqual({x.name for x in folder.iterdir()}, names)
        self.assertEqual((folder / "kraken-pc.pyzw").read_bytes(), self.program)
        (folder / "kraken-pc.pyzw").write_bytes(b"velho")
        (folder / "meu.txt").write_text("fica")
        self.assertEqual(self.go(self.exe, "/silencioso", f"/pasta:{folder}"), 0)
        self.assertEqual((folder / "kraken-pc.pyzw").read_bytes(), self.program)
        self.assertEqual(self.go(folder / "Kraken.exe", "/desinstalar", "/silencioso"), 0)
        for _ in range(100):  # quem apaga é a cópia que ele deixou rodando
            if {x.name for x in folder.iterdir()} == {"meu.txt"}:
                break
            time.sleep(0.1)
        self.assertEqual({x.name for x in folder.iterdir()}, {"meu.txt"})

    def test_a_janela_monta(self):
        self.assertEqual(self.go(self.exe, "/conferir"), 0)

    def test_tirar_de_uma_pasta_que_nao_e_dele_e_recusado(self):
        folder = self.root / "outra"
        folder.mkdir()
        (folder / "LICENSE.txt").write_text("de outro programa")
        self.assertEqual(self.go(self.exe, f"/tirar:{folder}", "/silencioso"), 1)
        self.assertEqual(self.go(self.exe, "/desinstalar", "/silencioso"), 1)
        self.assertTrue((folder / "LICENSE.txt").exists())


if __name__ == "__main__":
    unittest.main()
