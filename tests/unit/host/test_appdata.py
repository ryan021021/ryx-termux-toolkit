"""Cópia e volta dos dados de um app (ADR-0030)."""

from __future__ import annotations

import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ryx.core.outcome import UserError
from ryx.host import appdata
from tests.helpers import IS_WINDOWS, make_ctx

APP = "gotify"


class AppDataTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = make_ctx(Path(tmp.name), termux=True)[0].paths
        self.data = appdata.data(self.paths, APP)
        (self.data / "vazia").mkdir(parents=True)
        (self.data / "banco.db").write_bytes(b"um" * 1000)

    def restore(self, path):
        appdata.check(self.paths, APP, path.name)
        appdata.swap(self.paths, APP, appdata.unpack(self.paths, APP, path))

    def leftovers(self):
        return [item.name for item in self.data.parent.iterdir() if item.name != APP]

    def test_vai_e_volta_com_pasta_vazia_e_so_para_o_dono(self):
        path, skipped = appdata.save(self.paths, APP)
        self.assertEqual(skipped, 0)
        (self.data / "banco.db").write_bytes(b"dois")
        (self.data / "novo").write_text("x")
        self.restore(path)
        self.assertEqual((self.data / "banco.db").read_bytes(), b"um" * 1000)
        self.assertTrue((self.data / "vazia").is_dir())
        self.assertFalse((self.data / "novo").exists())
        self.assertEqual(self.leftovers(), [])
        if not IS_WINDOWS:
            self.assertEqual((self.data / "vazia").stat().st_mode & 0o777, 0o700)
            self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_copia_estragada_sem_soma_ou_de_nome_estranho_nao_entra(self):
        path, _ = appdata.save(self.paths, APP)
        raw = bytearray(path.read_bytes())
        raw[len(raw) // 2] ^= 1
        path.write_bytes(raw)
        with self.assertRaisesRegex(UserError, "a soma não bate"):
            appdata.check(self.paths, APP, path.name)
        appdata._seal(path).unlink()
        with self.assertRaisesRegex(UserError, "perdeu a soma"):
            appdata.check(self.paths, APP, path.name)
        for name in ("../../x", "20261231-101010.tar.gz/..", "x", "", "-rf"):
            with self.assertRaisesRegex(UserError, "inválido"):
                appdata.check(self.paths, APP, name)
        with self.assertRaisesRegex(UserError, "não achei"):
            appdata.check(self.paths, APP, "20200101-000000.tar.gz")

    def evil(self, *members):
        path = appdata.shelf(self.paths, APP) / "20261231-101010.tar.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(path, "w:gz") as tar:
            for info in members:
                info.size = 1 if info.isfile() else 0
                tar.addfile(info, io.BytesIO(b"x"))
        return path

    def test_copia_que_sai_da_pasta_ou_traz_atalho_nao_grava_nada(self):
        def item(name, kind=tarfile.REGTYPE, link=""):
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, link
            return info

        cases = (
            [item(f"{APP}/../../fora")],
            [item(APP, tarfile.DIRTYPE), item(f"{APP}/atalho", tarfile.SYMTYPE, "/etc/passwd")],
            [item(APP, tarfile.DIRTYPE), item(f"{APP}/fila", tarfile.FIFOTYPE)],
            [item("outro/arquivo")],
            [item(f"{APP}/a"), item("intruso")],
            [item(f"{APP}/ç\0b")],
        )
        for members in cases:
            with self.subTest(members[-1].name), self.assertRaises(UserError):
                appdata.unpack(self.paths, APP, self.evil(*members))
            self.assertEqual(self.leftovers(), [])
        self.assertFalse((self.paths.home / "fora").exists())
        self.assertEqual((self.data / "banco.db").read_bytes(), b"um" * 1000)

    @unittest.skipIf(IS_WINDOWS, "atalho pede permissão no Windows")
    def test_atalho_fica_de_fora(self):
        (self.data / "atalho").symlink_to("/etc/passwd")
        path, skipped = appdata.save(self.paths, APP)
        self.assertEqual(skipped, 1)
        self.restore(path)
        self.assertFalse((self.data / "atalho").is_symlink())

    @unittest.skipUnless(hasattr(os, "link"), "o Python do Termux não tem os.link")
    def test_nome_dobrado_entra_inteiro(self):
        os.link(self.data / "banco.db", self.data / "igual.db")
        path, skipped = appdata.save(self.paths, APP)
        self.assertEqual(skipped, 0)
        self.restore(path)
        self.assertEqual((self.data / "igual.db").read_bytes(), b"um" * 1000)

    def test_ficam_as_mais_novas_e_a_que_esta_voltando(self):
        paths = [appdata.save(self.paths, APP)[0] for _ in range(appdata.KEEP)]
        self.assertEqual(appdata.copies(self.paths, APP), paths[::-1])
        newest, _ = appdata.save(self.paths, APP, spare=paths[0].name)
        kept = [item.name for item in appdata.copies(self.paths, APP)]
        self.assertEqual((kept[0], kept[-1]), (newest.name, paths[0].name))
        appdata.save(self.paths, APP)
        self.assertEqual(len(appdata.copies(self.paths, APP)), appdata.KEEP)
        self.assertEqual(len(list(newest.parent.iterdir())), 2 * appdata.KEEP)

    def test_relogio_que_volta_nao_apaga_a_copia_nova(self):
        for year in ("2026", "2020", "2020", "2020", "2020", "2020", "2020"):
            with mock.patch.object(appdata.time, "strftime", return_value=f"{year}0101000000"):
                path, _ = appdata.save(self.paths, APP)
            self.assertEqual(appdata.copies(self.paths, APP)[0], path)
        appdata.check(self.paths, APP, path.name)

    def test_sem_espaco_nao_comeca(self):
        full = mock.Mock(free=appdata.ROOM_BYTES)
        with (
            mock.patch.object(appdata.shutil, "disk_usage", return_value=full),
            self.assertRaisesRegex(UserError, "falta espaço"),
        ):
            appdata.save(self.paths, APP)
        self.assertEqual(appdata.copies(self.paths, APP), [])

    def test_troca_que_falha_devolve_os_dados(self):
        path, _ = appdata.save(self.paths, APP)
        (self.data / "banco.db").write_bytes(b"agora")
        box, real = appdata.unpack(self.paths, APP, path), os.rename

        def rename(old, new):
            if Path(old) == box / APP:
                raise OSError(5, "disco")
            real(old, new)

        with mock.patch.object(appdata.os, "rename", rename), self.assertRaises(UserError):
            appdata.swap(self.paths, APP, box)
        self.assertEqual((self.data / "banco.db").read_bytes(), b"agora")

    def test_sem_dados_nao_ha_o_que_copiar(self):
        with self.assertRaisesRegex(UserError, "ainda não gravou nada"):
            appdata.save(self.paths, "dufs")
        self.assertIsNone(appdata.overview(self.paths, "dufs")["bytes"])


if __name__ == "__main__":
    unittest.main()
