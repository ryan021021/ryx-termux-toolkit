"""Grok (ADR-0009), com um servidor falso no lugar da xAI. A API de verdade: NOT RUN."""

from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from ryx.ai import dialogue, grok, providers
from ryx.ai.adapters.grok import Grok
from ryx.ai.providers import ProviderError
from ryx.core.outcome import UserError
from tests.helpers import IS_WINDOWS, make_ctx, write
from tests.unit.ai.test_providers import FakeServer

KEY = "xai-" + "a" * 60
SPOKEN = {
    "status": "completed",
    "output": [
        {"type": "reasoning", "summary": [{"type": "summary_text", "text": "pensando"}]},
        {"type": "message", "content": [{"type": "output_text", "text": "ola"}]},
    ],
    "usage": {"input_tokens": 10, "output_tokens": 2, "cost_in_usd_ticks": 158_500_000},
}


class GrokCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx, self.lines = make_ctx(Path(tmp.name))
        write(self.ctx.paths.config_dir / "config.toml", "")
        self.paths = self.ctx.paths
        self.server = FakeServer()
        self.addCleanup(self.server.close)
        self.server.routes = {
            "/v1/models": (200, {"data": [{"id": grok.DEFAULT_MODEL}]}),
            "/v1/responses": (200, SPOKEN),
        }
        self.spent = []
        self.model = Grok(grok.Settings(KEY), 5, lambda: self.spent.append(1), url=self.server.url)


class AccountTest(GrokCase):
    def test_chave_so_do_dono_fora_do_backup_e_nunca_no_erro(self):
        grok.save(self.paths, grok.Settings(KEY))
        self.assertEqual(grok.load(self.paths).key, KEY)
        self.assertNotIn(KEY, repr(grok.load(self.paths)))
        path = grok.secret_path(self.paths)
        self.assertNotIn(self.paths.config_dir, path.parents)
        if not IS_WINDOWS:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        write(path, f'{{"key": "{KEY}", "model": 1, "max_tokens": 1, "daily": 1}}')
        with self.assertRaises(UserError) as caught:
            grok.load(self.paths)
        self.assertNotIn(KEY, str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)

    def test_valores_de_fora_da_faixa(self):
        for bad in (
            grok.Settings("curta"),
            grok.Settings(KEY + "\n"),
            grok.Settings(KEY, model="../x"),
            grok.Settings(KEY, max_tokens=0),
            grok.Settings(KEY, daily=grok.MAX_DAILY + 1),
        ):
            with self.subTest(repr(bad)), self.assertRaises(UserError):
                grok.check(bad)

    def test_teto_do_dia_conta_antes_e_zera_no_outro_dia(self):
        day = datetime(2026, 1, 2, tzinfo=UTC)
        with mock.patch.object(grok.capabilities, "utcnow", lambda: day):
            grok.spend(self.paths, 2)
            grok.spend(self.paths, 2)
            with self.assertRaisesRegex(UserError, "teto de 2"):
                grok.spend(self.paths, 2)
            self.assertEqual(grok.used_today(self.paths), 2)
        later = datetime(2026, 1, 3, tzinfo=UTC)
        with mock.patch.object(grok.capabilities, "utcnow", lambda: later):
            grok.spend(self.paths, 2)
            self.assertEqual(grok.used_today(self.paths), 1)

    def test_conta_ilegivel_nao_libera_gasto(self):
        write(self.paths.state_dir / "grok-uso.json", "x")
        with self.assertRaisesRegex(UserError, "ilegível"):
            grok.spend(self.paths, 50)


class ModelTest(GrokCase):
    def test_conversa_leva_a_chave_nao_guarda_e_le_o_custo(self):
        reply = self.model.chat([{"role": "user", "content": "oi"}], 100, "regra")
        path, headers, body = self.server.seen[0]
        self.assertEqual((path, headers["Authorization"]), ("/v1/responses", f"Bearer {KEY}"))
        self.assertEqual((body["store"], body["instructions"]), (False, "regra"))
        self.assertNotIn("tools", body)
        self.assertEqual((reply.text, reply.stop), ("ola", "end"))
        self.assertAlmostEqual(reply.cost_usd, 0.01585)
        self.assertEqual(self.spent, [1])

    def test_teto_batido_nao_abre_conexao(self):
        def refuse():
            raise UserError("teto")

        model = Grok(grok.Settings(KEY), 5, refuse, url=self.server.url)
        with self.assertRaisesRegex(UserError, "teto"):
            model.chat([{"role": "user", "content": "oi"}], 100)
        self.assertEqual(self.server.seen, [])

    def test_estado_diz_a_verdade(self):
        self.assertEqual(self.model.probe().state, providers.HEALTHY)
        self.server.routes["/v1/models"] = (200, {"data": [{"id": "outro"}]})
        self.assertEqual(self.model.probe().state, providers.DEGRADED)
        self.server.routes["/v1/models"] = (401, {})
        found = self.model.probe()
        self.assertEqual(found.state, providers.AUTHENTICATION_REQUIRED)
        self.assertNotIn(KEY, found.detail)
        self.assertEqual(Grok(None, 5).probe().state, providers.CONFIGURATION_REQUIRED)
        self.assertEqual(self.spent, [])  # conferir não gera nem gasta

    def test_resposta_ruim_vira_erro_e_nao_texto_vazio(self):
        for body in (
            {"status": "completed", "output": []},
            {"status": "incomplete", "output": [{"type": "reasoning"}]},
            {"output": "x"},
            {"output": [{"type": "message", "content": [{"text": 3}, 4]}]},
        ):
            with self.subTest(body), self.assertRaises(ProviderError):
                self.server.routes["/v1/responses"] = (200, body)
                self.model.chat([{"role": "user", "content": "oi"}], 100)

    def test_sem_chave_ou_sem_marca_nada_sai(self):
        history = [{"role": "user", "content": "oi"}]
        with self.assertRaisesRegex(UserError, "para fora do aparelho"):
            dialogue.converse(self.ctx, "grok", history, {}, False, False)
        with self.assertRaisesRegex((UserError, ProviderError), "grok-set"):
            dialogue.converse(self.ctx, "grok", history, {}, True, False)


if __name__ == "__main__":
    unittest.main()
