"""O painel como app (ADR-0012): sessão que dura, convite de um uso e comando `ryx app`."""

from __future__ import annotations

import argparse
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ryx.core.outcome import UserError
from ryx.modules import app as cli
from ryx.network import panel_app
from tests.helpers import IS_WINDOWS, make_ctx, write


class AppCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx, self.lines = make_ctx(Path(tmp.name), termux=True)
        self.paths = self.ctx.paths

    def ryx(self, action, **extra):
        self.lines.clear()
        given = {"apply": False, "yes": False, "browser": False, **extra}
        return cli.run(argparse.Namespace(action=action, **given), self.ctx), "\n".join(self.lines)


class InviteTest(AppCase):
    def token(self):
        return panel_app.invite(self.paths).partition("token=")[2]

    def test_vale_uma_vez_e_o_novo_cancela_o_velho(self):
        old, new = self.token(), self.token()
        self.assertFalse(panel_app.redeem(self.paths, old))
        self.assertTrue(panel_app.redeem(self.paths, new))
        self.assertFalse(panel_app.redeem(self.paths, new))

    def test_vence_e_relogio_adiantado_nao_estica(self):
        token = self.token()
        now = panel_app.time.time()
        for moment in (now + panel_app.INVITE_S + 1, now - 3600):
            with mock.patch.object(panel_app.time, "time", return_value=moment):
                self.assertFalse(panel_app.redeem(self.paths, token))
        self.assertTrue(panel_app.redeem(self.paths, token))

    def test_o_convite_nao_fica_escrito_no_disco(self):
        token = self.token()
        for path in self.paths.state_dir.iterdir():
            self.assertNotIn(token, path.read_text(encoding="utf-8"))
            if not IS_WINDOWS and path.suffix == ".json":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_sem_convite_ou_arquivo_ruim_ninguem_entra(self):
        self.assertFalse(panel_app.redeem(self.paths, "x"))
        write(self.paths.state_dir / "painel-convite.json", '{"digest": 1, "until": "x"}')
        self.assertFalse(panel_app.redeem(self.paths, "x"))
        self.assertFalse(panel_app.redeem(self.paths, "\udcff"))


class SessionTest(AppCase):
    def test_a_mesma_ate_sair(self):
        first = panel_app.key(self.paths)
        self.assertEqual(panel_app.key(self.paths), first)
        self.assertEqual(first[0], panel_app.PORT)
        self.ryx("logout", apply=True)
        self.assertEqual(panel_app.key(self.paths), first)
        self.ryx("logout", apply=True, yes=True)
        self.assertNotEqual(panel_app.key(self.paths)[1], first[1])

    def test_arquivo_ruim_nao_vira_sessao_nem_aparece_no_erro(self):
        write(panel_app.key_path(self.paths), '{"port": 8765, "session": "curta"}')
        with self.assertRaises(UserError) as caught:
            panel_app.key(self.paths)
        self.assertNotIn("curta", str(caught.exception))


class CommandTest(AppCase):
    def test_fora_do_ar_nao_da_convite(self):
        with mock.patch.object(cli.server, "port_open", return_value=False):
            self.assertIn("fora do ar", self.ryx("status")[1])
            with self.assertRaisesRegex(UserError, "ryx app install"):
                self.ryx("open")

    def test_no_ar_mostra_o_endereco_ou_abre_sem_mostrar(self):
        panel_app.key(self.paths)
        done = mock.Mock(returncode=0)
        with (
            mock.patch.object(cli.server, "port_open", return_value=True),
            mock.patch.object(cli.shutil, "which", return_value="/bin/termux-open-url"),
            mock.patch.object(cli.subprocess, "run", return_value=done) as ran,
        ):
            self.assertIn("no ar", self.ryx("status")[1])
            self.assertIn("http://127.0.0.1:8765/?token=", self.ryx("open")[1])
            _, out = self.ryx("open", browser=True)
        self.assertNotIn("token=", out)
        self.assertEqual(ran.call_args.args[0][0], "termux-open-url")


if __name__ == "__main__":
    unittest.main()
