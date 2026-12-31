"""Programas de fora do Termux (ADR-0031), com npm e pip de mentira."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from ryx.core.outcome import UserError
from ryx.shop import apps, outside, store
from ryx.shop.outside import NPM, PYPI, Outside
from tests.helpers import IS_WINDOWS, make_ctx

CLAW = Outside(NPM, "@casa/bot", "1.2.3", "2026-12-31", "bot.mjs", "bot", env=("CASA={data}",))
BOOK = Outside(PYPI, "agenda", "3.9.4", "2026-12-31", "agenda", "agenda")


class FakeRunner:
    """No lugar do npm, do pip e do próprio programa aberto com `--version`."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.version, self.install, self.opens = "1.2.3", 0, 0

    def __call__(self, command, folder, _timeout):
        self.calls.append(command)
        if command[-1] == "--version":
            return self.opens, "linha\nnão abriu\x1b[2J"
        place = folder / "node_modules" / "@casa/bot"
        place.mkdir(parents=True, exist_ok=True)
        (place / "package.json").write_text(json.dumps({"version": self.version}))
        (place / "bot.mjs").write_text(self.version)
        return self.install, "faltou rede"


class OutsideTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx, _ = make_ctx(self.root)
        self.paths, self.run = self.ctx.paths, FakeRunner()
        self.prefix = self.root / "usr"
        (self.prefix / "bin").mkdir(parents=True)
        patch = mock.patch.object(outside.shutil, "which", lambda name: str(self.root / name))
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, item=CLAW):
        place = outside.build(self.paths, "bot", item, self.run, str(self.prefix))
        outside.swap(self.paths, "bot", place)

    def names(self):
        return sorted(x.name for x in outside.root(self.paths).iterdir())

    def test_nada_do_pacote_executa_na_instalacao_e_a_versao_e_fixa(self):
        [npm] = outside.steps(CLAW, self.root)
        self.assertIn("--ignore-scripts", npm)
        self.assertEqual(npm[npm.index("--before") + 1], "2026-12-31T23:59:59Z")
        self.assertEqual(npm[-1], "@casa/bot@1.2.3")
        _venv, pip = outside.steps(BOOK, self.root)
        self.assertIn("--only-binary=:all:", pip)
        self.assertEqual(pip[pip.index("--uploaded-prior-to") + 1], "2026-12-31T23:59:59Z")
        self.assertEqual(pip[-1], "agenda==3.9.4")

    def test_troca_so_depois_de_abrir_e_da_para_desfazer(self):
        self.put()
        self.assertEqual(outside.version(self.paths, "bot"), "1.2.3")
        self.run.version = "2.0.0"
        self.put(replace(CLAW, version="2.0.0"))
        self.assertEqual(outside.version(self.paths, "bot"), "2.0.0")
        self.assertTrue(outside.undo(self.paths, "bot"))
        self.assertEqual(outside.version(self.paths, "bot"), "1.2.3")
        self.assertEqual(self.names(), ["bot"])
        self.assertFalse(outside.undo(self.paths, "bot"))

    def test_o_que_da_errado_nao_mexe_na_que_esta_em_uso(self):
        self.put()
        for change in ({"version": "9.9.9"}, {"install": 1}, {"opens": 1}):
            with self.subTest(change):
                self.run = FakeRunner()
                for name, value in change.items():
                    setattr(self.run, name, value)
                with self.assertRaises(UserError) as caught:
                    self.put()
                self.assertNotIn("\x1b", str(caught.exception))
                self.assertEqual(self.names(), ["bot"])
                self.assertEqual(outside.version(self.paths, "bot"), "1.2.3")

    def test_sobra_de_instalacao_interrompida_sai_na_proxima(self):
        (outside.root(self.paths) / ".novo-bot-abc" / "x").mkdir(parents=True)
        self.put()
        self.assertEqual(self.names(), ["bot"])

    def test_versao_nova_ou_python_trocado_pede_de_novo(self):
        self.assertIsNone(outside.stale(self.paths, "bot", CLAW))
        self.put()
        self.assertIsNone(outside.stale(self.paths, "bot", CLAW))
        self.assertEqual(
            outside.stale(self.paths, "bot", replace(CLAW, version="1.3.0")), "1.2.3 -> 1.3.0"
        )
        sheet = outside.root(self.paths) / "bot" / outside.RECEIPT
        sheet.write_text(json.dumps({"version": BOOK.version, "python": "3.1"}))
        self.assertIn("Python", outside.stale(self.paths, "bot", BOOK) or "")
        for bad in ("", "[]", '{"version": 1}', "[" * 9999):
            sheet.write_text(bad)
            self.assertIsNone(outside.version(self.paths, "bot"))

    def test_comando_de_outro_programa_nao_e_tocado(self):
        self.put()
        path, data = self.prefix / "bin" / "bot", self.root / "dados da casa"

        def publish():
            return outside.publish(self.paths, "bot", CLAW, str(self.prefix), data)

        self.assertEqual(publish(), "bot")
        self.assertEqual(publish(), "bot")  # o nosso pode ser refeito
        text = path.read_text()
        self.assertTrue(text.startswith(f"#!{self.prefix}/bin/sh\n"))
        self.assertIn(f"'CASA={data}'", text)
        path.write_text("#!/bin/sh\necho da pessoa\n")
        self.assertIsNone(publish())
        outside.remove(self.paths, "bot", CLAW, str(self.prefix))
        self.assertIn("da pessoa", path.read_text())
        self.assertEqual(self.names(), [])

    @unittest.skipIf(IS_WINDOWS, "atalho pede permissão no Windows")
    def test_atalho_da_pessoa_com_o_mesmo_nome_fica(self):
        self.put()
        path = self.prefix / "bin" / "bot"
        path.symlink_to(self.root / "nao-existe")
        self.assertIsNone(
            outside.publish(self.paths, "bot", CLAW, str(self.prefix), self.root / "d")
        )
        self.assertTrue(path.is_symlink())

    def test_pede_so_o_que_falta_do_termux_e_respeita_o_node_da_pessoa(self):
        self.assertEqual(outside.packages(CLAW, set()), ["nodejs", "npm"])
        self.assertEqual(outside.packages(CLAW, {"nodejs-lts"}), ["npm"])
        self.assertEqual(outside.packages(BOOK, {"python-pip"}), [])


class ShopWindowTest(unittest.TestCase):
    """O que a vitrine promete dos programas de fora."""

    items = [app for app in store.APPS if app.outside]

    def test_versao_exata_no_registro_certo_e_id_livre(self):
        self.assertGreaterEqual(len(self.items), 6)
        for app in self.items:
            with self.subTest(app.id):
                item = app.outside
                self.assertIn(item.registry, (NPM, PYPI))
                self.assertRegex(item.name, apps.RE_REGISTRY)
                self.assertRegex(item.version, apps.RE_EXACT)
                self.assertRegex(item.day, r"\A\d{4}-\d\d-\d\d\Z")
                self.assertEqual(app.package, app.id)
                self.assertTrue(app.web or item.command)
                if app.web:
                    self.assertIn("{open}", app.web.argv)
                    self.assertIn(store.SECRET, dict(app.web.files), "página sem senha")

    def test_a_senha_da_config_e_a_que_a_pessoa_ve(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, app = Path(tmp), store.CATALOGUE["radicale"]
            store.prepare(app, home)
            folder = store.data_dir(app, home)
            secret = (folder / store.SECRET).read_text()
            self.assertGreater(len(secret), 20)
            self.assertEqual((folder / "usuarios").read_text(), f"admin:{secret}\n")
            store.prepare(app, home)
            self.assertEqual((folder / store.SECRET).read_text(), secret)
            self.assertIn("127.0.0.1:5232", (folder / "config.ini").read_text())


if __name__ == "__main__":
    unittest.main()
