"""Agentes que rodam sozinhos (ADR-0018): hora, teto, permissão e queda. Modelo de mentira."""

from __future__ import annotations

import argparse
import logging
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from ryx import agents, bot
from ryx.modules import UserError
from ryx.modules import agents as cli
from tests.helpers import make_ctx, write

NOW = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
LOGGER = logging.getLogger("ryx-test")


class AgentCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx, self.lines = make_ctx(Path(tmp.name))
        write(self.ctx.paths.config_dir / "config.toml", "")
        self.paths, self.now = self.ctx.paths, NOW
        clock = mock.patch.object(agents.capabilities, "utcnow", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.asked, self.sent = [], []

    def add(self, name="vigia", **extra):
        given = {"template": "vigia", "share": True, "telegram": True, **extra}
        agents.add(self.paths, agents.make(name, "grok", given.pop("every", 60), **given))

    def go(self, name="vigia", forced=False, answer=None):
        def reply(_agent, text):
            self.asked.append(text)
            return "tudo certo"

        return agents.run_one(
            self.paths,
            name,
            answer or reply,
            lambda: "bateria: 50%",
            lambda agent, text: self.sent.append((agent["name"], text)),
            LOGGER,
            forced,
        )


class MakeTest(AgentCase):
    def test_o_que_sai_do_aparelho_ou_pesa_precisa_da_marca(self):
        with self.assertRaisesRegex(UserError, "para fora do aparelho"):
            agents.make("a", "grok", 60, template="vigia", heavy=True)
        with self.assertRaisesRegex(UserError, "esquenta"):
            agents.make("a", "llama", 60, template="vigia", share=True)

    def test_recusa_o_que_nao_da(self):
        good = {"template": "vigia", "share": True}
        for args, extra in (
            (("A b", "grok", 60), good),
            (("../x", "grok", 60), good),
            (("a", "rules", 60), good),
            (("a", "grok", 1), good),
            (("a", "grok", 60), {"share": True}),
            (("a", "grok", 60), {**good, "task": "oi"}),
            (("a", "grok", 60), {"share": True, "template": "nada"}),
            (("a", "grok", 60), {"share": True, "task": "x" * 2001}),
            (("a", "grok", 60), {**good, "daily": 97}),
        ):
            with self.subTest(args, extra=extra), self.assertRaises(UserError):
                agents.make(*args, **extra)

    def test_nome_repetido_teto_de_agentes_e_arquivo_ruim(self):
        self.add()
        with self.assertRaisesRegex(UserError, "já existe"):
            agents.refuse_new(self.paths, "vigia")
        for number in range(agents.MAX_AGENTS - 1):
            self.add(f"a{number}")
        with self.assertRaisesRegex(UserError, "máximo"):
            agents.refuse_new(self.paths, "outro")
        write(agents.path_of(self.paths), '{"version": 1, "agents": [{"name": "../x"}]}')
        with self.assertRaisesRegex(UserError, "formato inválido"):
            agents.load(self.paths)


class RunTest(AgentCase):
    def test_roda_na_hora_leva_as_medidas_e_avisa(self):
        self.add()
        self.assertEqual(self.go(), (True, "tudo certo"))
        self.assertIn("DADOS\nbateria: 50%", self.asked[0])
        self.assertEqual(self.sent, [("vigia", "tudo certo")])
        self.assertIsNone(self.go())  # ainda não é hora
        self.now += timedelta(minutes=61)
        self.assertIsNotNone(self.go())
        self.assertEqual(len(agents.get(self.paths, "vigia")["history"]), 2)

    def test_teto_do_dia_vale_ate_para_rodar_agora_e_vira_a_noite(self):
        self.add(daily=1)
        self.go()
        with self.assertRaisesRegex(UserError, "teto dele"):
            self.go(forced=True)
        due = agents.next_run(agents.get(self.paths, "vigia"), self.now)
        self.assertEqual(due, datetime(2026, 1, 3, tzinfo=UTC))
        self.now = due
        self.assertIsNotNone(self.go())

    def test_queda_no_meio_conta_e_nao_repete_na_mesma_hora(self):
        self.add()

        def dies(_agent, _text):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.go(answer=dies)
        self.assertIsNone(self.go())
        self.assertEqual(agents.get(self.paths, "vigia")["count"], 1)

    def test_atrasado_roda_uma_vez_so(self):
        self.add()
        self.go()
        self.now += timedelta(hours=9)
        self.assertIsNotNone(self.go())
        self.assertIsNone(self.go())

    def test_relogio_que_voltou_nao_trava_o_agente(self):
        self.add()
        self.go()
        self.now -= timedelta(days=3)
        self.assertIsNotNone(self.go())

    def test_erro_fica_no_historico_sem_detalhe_interno_e_nao_vai_ao_telegram(self):
        self.add()

        def broken(_agent, _text):
            raise ValueError("segredo interno")

        self.assertEqual(self.go(answer=broken), (False, "erro interno (ValueError)"))
        self.assertEqual(self.sent, [])

    def test_pausado_so_roda_a_mao_e_apagado_nao_volta(self):
        self.add()
        agents.switch(self.paths, "vigia", False)
        self.assertIsNone(self.go())
        self.assertIsNotNone(self.go(forced=True))

        def removed(_agent, _text):
            agents.remove(self.paths, "vigia")
            return "tarde"

        self.go(forced=True, answer=removed)
        self.assertEqual(agents.load(self.paths), {})

    def test_laco_roda_so_quem_esta_na_hora(self):
        self.add("um")
        self.add("dois")
        agents.switch(self.paths, "dois", False)
        ran = []
        agents.loop(self.paths, ran.append, LOGGER, sleep=lambda _s: None, rounds=1)
        self.assertEqual(ran, ["um"])

    def test_arquivo_ruim_nao_derruba_o_laco(self):
        write(agents.path_of(self.paths), "x")
        agents.loop(self.paths, self.fail, LOGGER, sleep=lambda _s: None, rounds=2)


class CommandTest(AgentCase):
    def ryx(self, action, name="vigia", apply=False, yes=False, **extra):
        self.lines.clear()
        given = {"brain": "llama", "every": 60, "template": "vigia", "task": "", "daily": 0,
                 "measures": False, "telegram": "nao", "allow": "sim", **extra}  # fmt: skip
        args = argparse.Namespace(action=action, name=name, apply=apply, yes=yes, **given)
        return cli.run(args, self.ctx), "\n".join(self.lines)

    def test_criar_simula_e_diz_que_sai_do_aparelho(self):
        _, out = self.ryx("create", brain="grok", apply=True)
        self.assertIn("[simulação]", out)
        self.assertIn("sai do aparelho", out)
        self.assertEqual(agents.load(self.paths), {})
        self.ryx("create", apply=True, yes=True)
        self.assertEqual(list(agents.load(self.paths)), ["vigia"])

    def test_telegram_sem_bot_e_recusado(self):
        with self.assertRaisesRegex(UserError, "ryx bot setup"):
            self.ryx("create", telegram="sim")
        bot.save(self.paths, "123456789:" + "A" * 35, 42, "meu_bot")
        self.assertIn("[simulação]", self.ryx("create", telegram="sim")[1])

    def test_rodar_agora_usa_o_modelo_com_a_regra_de_so_texto(self):
        self.add(telegram=False)
        self.assertIn("[simulação]", self.ryx("once", apply=True)[1])
        found = mock.Mock(text="linha 1\n\x1b[2Jlinha 2")
        with mock.patch.object(cli.ai, "converse", return_value=found) as asked:
            code, out = self.ryx("once", apply=True, yes=True)
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)
        self.assertEqual(asked.call_args.args[1], "grok")
        self.assertEqual(asked.call_args.args[-1], agents.SYSTEM)

    def test_mudar_e_ver(self):
        self.add()
        self.assertIn("[simulação]", self.ryx("remove")[1])
        self.ryx("pause", apply=True, yes=True)
        self.assertIn("pausado", self.ryx("list")[1])
        self.assertIn("ainda não rodou", self.ryx("show")[1])
        self.ryx("remove", apply=True, yes=True)
        self.assertEqual(agents.load(self.paths), {})
        with self.assertRaisesRegex(UserError, "não existe agente"):
            self.ryx("pause")


if __name__ == "__main__":
    unittest.main()
