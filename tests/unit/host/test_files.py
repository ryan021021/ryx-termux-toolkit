"""Arquivos em prateleiras (ADR-0025) e manutenção (ADR-0024)."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ryx.core.outcome import UserError
from ryx.host import files, upkeep
from ryx.host.backup import list_backups
from ryx.work.scheduler import Facts
from tests.helpers import IS_WINDOWS, make_ctx, write


class FilesCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ctx, self.lines = make_ctx(self.root)
        self.paths = self.ctx.paths
        self.box = files.shelf(self.paths, "arquivos", writing=True).path

    def put(self, path, data=b"oi", **more):
        return files.receive(self.paths, "arquivos", path, len(data), io.BytesIO(data).read, **more)


class ShelfTest(FilesCase):
    def test_nome_que_sai_da_pasta_e_recusado(self):
        bad = ["..", "a/../b", ".", "a\0b", "a\nb", "a\\b", ".lixeira/x", "x" * 201, "\udcff",
               "/".join("a" * 21)]  # fmt: skip
        for path in bad:
            for work in (
                lambda p: files.listing(self.paths, "arquivos", p),
                lambda p: files.read_text(self.paths, "arquivos", p),
                lambda p: self.put(p),
                lambda p: files.trash(self.paths, "arquivos", p),
            ):
                with self.subTest(path=path[:20]), self.assertRaises(UserError):
                    work(path)
        for shelf in ("config", "", "../..", "estado"):
            with self.assertRaises(UserError):
                files.listing(self.paths, shelf, "")

    @unittest.skipIf(IS_WINDOWS, "link pede permissão no Windows")
    def test_atalho_nunca_e_seguido(self):
        secret = write(self.root / "fora" / "chave", "segredo")
        (self.box / "a").symlink_to(secret)
        (self.box / "b").symlink_to(secret.parent)
        for path in ("a", "b/chave"):
            with self.subTest(path), self.assertRaises(UserError):
                files.read_text(self.paths, "arquivos", path)
            with self.subTest(path), self.assertRaises(UserError):
                files.trash(self.paths, "arquivos", path)
        with self.assertRaises(UserError):
            self.put("b/novo")
        with self.assertRaises(UserError):
            files.save_text(self.paths, "arquivos", "a", "x", "")
        kinds = [item["kind"] for item in files.listing(self.paths, "arquivos", "")["items"]]
        self.assertEqual(kinds, ["atalho", "atalho"])
        self.assertEqual(secret.read_text(), "segredo")
        with self.assertRaises(UserError):  # trocado por atalho depois da conferência
            files._open(self.box / "a")

    @unittest.skipIf(IS_WINDOWS, "FIFO só existe no Termux")
    def test_fifo_nao_trava(self):
        os.mkfifo(self.box / "f")
        with self.assertRaises(UserError):
            files.read_text(self.paths, "arquivos", "f")

    def test_pasta_no_lugar_do_texto_e_recusada(self):
        (self.box / "casa").mkdir()
        for work in (
            lambda: files.read_text(self.paths, "arquivos", "casa"),
            lambda: files.save_text(self.paths, "arquivos", "casa", "oi", ""),
        ):
            with self.assertRaises(UserError):
                work()
        self.assertEqual([x.name for x in self.box.iterdir()], ["casa"])

    def test_so_grava_onde_nao_ha_programa(self):
        for shelf in ("projetos", "apps", "copias", "respostas"):
            with self.subTest(shelf), self.assertRaisesRegex(UserError, "só para ver"):
                files.receive(self.paths, shelf, "x", 1, io.BytesIO(b"x").read)
            with self.assertRaises(UserError):
                files.save_text(self.paths, shelf, "x", "x", "")
        self.assertEqual(files.listing(self.paths, "projetos", "")["items"], [])

    def test_envio_que_para_no_meio_nao_deixa_nada(self):
        with self.assertRaisesRegex(UserError, "parou no meio"):
            files.receive(self.paths, "arquivos", "x", 100, io.BytesIO(b"abc").read)
        with self.assertRaises(ConnectionError):
            files.receive(
                self.paths, "arquivos", "x", 9, mock.Mock(side_effect=ConnectionError("caiu"))
            )
        self.assertEqual(list(self.box.iterdir()), [])

    def test_sem_espaco_ou_grande_demais_recusa_antes(self):
        read = mock.Mock()
        for size in (files.MAX_UPLOAD_BYTES + 1, files.MAX_UPLOAD_BYTES):
            usage = mock.Mock(free=files.MAX_UPLOAD_BYTES)
            with mock.patch.object(files.shutil, "disk_usage", lambda _p, u=usage: u):
                with self.assertRaises(UserError):
                    files.receive(self.paths, "arquivos", "x", size, read)
        read.assert_not_called()

    def test_nome_repetido_ganha_numero(self):
        names = [self.put("a.txt")["name"] for _ in range(3)]
        self.assertEqual(names, ["a.txt", "a (2).txt", "a (3).txt"])

    def test_edicao_nao_perde_mudanca_dos_outros(self):
        files.save_text(self.paths, "arquivos", "n.txt", "um", "")
        found = files.read_text(self.paths, "arquivos", "n.txt")
        write(self.box / "n.txt", "outro")
        with self.assertRaisesRegex(UserError, "mudou"):
            files.save_text(self.paths, "arquivos", "n.txt", "dois", found["base"])
        with self.assertRaises(UserError):
            files.save_text(self.paths, "arquivos", "n.txt", "dois", "")
        base = files.read_text(self.paths, "arquivos", "n.txt")["base"]
        files.save_text(self.paths, "arquivos", "n.txt", "dois", base)
        self.assertEqual((self.box / "n.txt").read_text(), "dois")

    def test_binario_e_texto_enorme_nao_abrem_como_texto(self):
        self.put("bin", b"\xff\xfe\0")
        self.put("nulo", b"a\0b")
        self.put("big", b"x" * (files.MAX_TEXT_BYTES + 1))
        for name in ("bin", "nulo", "big"):
            with self.subTest(name), self.assertRaises(UserError):
                files.read_text(self.paths, "arquivos", name)

    def test_lixeira_vai_volta_e_esvazia(self):
        files.make_folder(self.paths, "arquivos", "p")
        self.put("p/a.txt", b"um")
        first = files.trash(self.paths, "arquivos", "p/a.txt")
        self.put("p/a.txt", b"dois")
        self.assertEqual(files.restore(self.paths, "arquivos", first), "p/a (2).txt")
        second = files.trash(self.paths, "arquivos", "p")
        self.assertEqual([i["path"] for i in files.trash_list(self.paths)], ["p"])
        self.assertEqual(files.listing(self.paths, "arquivos", "")["items"], [])
        self.assertEqual(
            files.empty_trash(self.paths, False), (1, files.empty_trash(self.paths, False)[1])
        )
        files.empty_trash(self.paths, True)
        self.assertEqual(files.trash_list(self.paths), [])
        for ident in (second, "../x", "1" * 10 + "-" + "a" * 8):
            with self.assertRaises(UserError):
                files.restore(self.paths, "arquivos", ident)

    def test_mover_nao_apaga_nem_entra_em_si(self):
        files.make_folder(self.paths, "arquivos", "p")
        self.put("a")
        self.put("b")
        for source, target in (("a", "b"), ("p", "p/x"), ("nada", "x"), ("", "x"), ("a", "")):
            with self.subTest(source=source), self.assertRaises(UserError):
                files.move(self.paths, "arquivos", source, target)
        files.move(self.paths, "arquivos", "a", "p/a")
        self.assertTrue((self.box / "p" / "a").is_file())


class UpkeepTest(FilesCase):
    def test_limpeza_so_leva_o_que_se_baixa_de_novo(self):
        prefix = self.root / "t" / "files" / "usr"
        kept = write(self.paths.home / "ryx-apps" / "x" / "dado", "a" * 50)
        gone = write(self.paths.home / ".cache" / "pip" / "h" / "x", "a" * 100)
        deb = write(self.root / "t" / "cache" / "apt" / "archives" / "x.deb", "a" * 30)
        lock = write(deb.with_name("lock"), "")
        self.assertEqual([size for _t, size in upkeep.clean(self.paths, prefix, False)], [100, 30])
        self.assertTrue(gone.exists())
        self.assertEqual([size for _t, size in upkeep.clean(self.paths, prefix, True)], [100, 30])
        self.assertEqual([p.exists() for p in (kept, lock, gone, deb)], [True, True, False, False])

    def test_backup_diario_respeita_bateria_e_o_dia(self):
        write(self.paths.config_dir / "config.toml", "")
        now, low = time.time(), Facts(battery_percent=20, charging=False)
        good = Facts(battery_percent=20, charging=True)
        self.assertIsNone(upkeep.run_nightly(self.paths, 3, good, now))  # desligado
        upkeep.set_nightly(self.paths, True)
        self.assertIsNone(upkeep.run_nightly(self.paths, 3, low, now))
        self.assertIn("feito", upkeep.run_nightly(self.paths, 3, good, now))
        self.assertIsNone(upkeep.run_nightly(self.paths, 3, good, now + 3600))
        self.assertIsNotNone(upkeep.run_nightly(self.paths, 3, good, now + upkeep.DAY_S))
        self.assertEqual(len(list_backups(self.paths)), 2)

    def test_backup_que_falha_e_dito_e_espera_para_tentar(self):
        upkeep.set_nightly(self.paths, True)
        now, facts = time.time(), Facts()
        with mock.patch.object(upkeep, "create_backup", side_effect=OSError(28, "cheio")):
            self.assertIn("não deu certo", upkeep.run_nightly(self.paths, 3, facts, now))
            self.assertIsNone(upkeep.run_nightly(self.paths, 3, facts, now + 60))
        self.assertEqual(upkeep.nightly(self.paths)["last"], 0)

    def test_atualizacao_diaria_so_quando_a_pessoa_liga_e_longe_da_bateria(self):
        now, start = 10_000_000, mock.Mock()
        plugged, away = Facts(charging=True), Facts(charging=False, battery_percent=90)
        self.assertIsNone(upkeep.run_update(self.paths, plugged, now, start))
        upkeep.set_nightly(self.paths, True, upkeep.UPDATE)
        self.assertFalse(upkeep.nightly(self.paths)["on"])  # um não liga o outro
        self.assertIsNone(upkeep.run_update(self.paths, away, now, start))
        start.assert_not_called()
        self.assertIn("começou", upkeep.run_update(self.paths, plugged, now, start))
        self.assertIsNone(upkeep.run_update(self.paths, plugged, now + 3600 * 2, start))
        start.assert_called_once()
        start.side_effect = OSError("sem processo")
        later = now + upkeep.DAY_S
        self.assertIn("não deu certo", upkeep.run_update(self.paths, plugged, later, start))

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "precisa de /proc")
    def test_encerra_so_o_que_pode(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        waiter = __import__("threading").Thread(target=child.wait, daemon=True)
        waiter.start()
        self.addCleanup(child.kill)
        time.sleep(0.3)
        with self.assertRaisesRegex(UserError, "server stop"):
            from ryx.host.services import ServiceInfo

            upkeep.target(child.pid, [ServiceInfo("x", "RUNNING", True, child.pid, 1, True, "")])
        for pid in (os.getpid(), os.getppid(), 2**22 - 1):
            with self.subTest(pid), self.assertRaises(UserError):
                upkeep.target(pid, [])
        found = upkeep.target(child.pid, [])
        self.assertTrue(upkeep.end(child.pid, found["seconds"]))
        waiter.join(5)
        self.assertIsNotNone(child.returncode)
