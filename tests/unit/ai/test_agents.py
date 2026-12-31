"""Agentes que rodam sozinhos (ADR-0018): hora, gatilho, fonte, teto e queda. Modelo de mentira."""

from __future__ import annotations

import argparse
import json
import logging
import tempfile
import unittest
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from ryx.ai import agents, bot, dialogue, duty, templates
from ryx.core.outcome import UserError
from ryx.core.paths import agent_files
from ryx.modules import agents as cli
from ryx.work.facts import active_events
from ryx.work.scheduler import Facts
from tests.helpers import make_ctx, write

NOW = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
LOGGER = logging.getLogger("ryx-test")


class AgentCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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

    def go(self, name="vigia", forced=False, answer=None, active=(), **readers):
        def reply(_agent, text):
            self.asked.append(text)
            return "tudo certo", "grok"

        return duty.run_one(
            self.paths,
            name,
            answer or reply,
            {"aparelho": lambda _value: "bateria: 50%", **readers},
            lambda agent, text: self.sent.append((agent["name"], text)),
            LOGGER,
            forced,
            active,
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

    def test_agente_com_campo_faltando_ou_torto_nao_derruba_a_lista(self):
        good = agents.make("vigia", "llama", 60, task="oi", heavy=True)
        path = agents.path_of(self.paths)
        lost = {key: value for key, value in good.items() if key != "last_run"}
        write(path, json.dumps({"version": agents.VERSION, "agents": [lost]}))
        self.assertIsNone(agents.overview(self.paths)[0]["last_run"])  # é quem nunca rodou
        write(path, json.dumps({"version": agents.VERSION, "agents": [{**good, "template": []}]}))
        with self.assertRaisesRegex(UserError, "formato inválido"):
            agents.overview(self.paths)

    def test_modelo_pronto_que_precisa_de_fonte_cobra(self):
        for name, item in templates.TEMPLATES.items():
            value = {"pagina": "https://exemplo.com/", "arquivo": "a.txt", "registro": "sshd",
                     "agente": "outro"}  # fmt: skip
            source = [f"{item.needs}:{value[item.needs]}"] if item.needs else []
            with self.subTest(name):
                made = agents.make("a", "grok", template=name, share=True, sources=source)
                self.assertTrue(agents._valid(made))
                if item.needs:
                    with self.assertRaisesRegex(UserError, "precisa de uma fonte"):
                        agents.make("a", "grok", template=name, share=True)

    def test_fonte_perigosa_e_recusada(self):
        for source in ("arquivo:../x", "arquivo:/etc/passwd", "arquivo:a..b", "arquivo:", "x",
                       "registro:../x", "pagina:http://exemplo.com/", "pagina:https://127.0.0.1/",
                       "pagina:file:///x", "aparelho:x", "agente:A b", "comando:ls"):  # fmt: skip
            with self.subTest(source), self.assertRaises(UserError):
                agents.make("a", "grok", task="oi", share=True, sources=[source])
        with self.assertRaisesRegex(UserError, "use a fonte memoria"):
            agents.make("a", "grok", task="oi", share=True, sources=["agente:a"])

    def test_arquivo_so_da_pasta_dos_agentes(self):
        write(agent_files(self.paths) / "nota.txt", "oi")
        self.assertEqual(duty.read_file(self.paths, "nota.txt"), "oi")
        write(agent_files(self.paths).parent / "fora.txt", "não")
        for name in ("../fora.txt", "sumiu.txt", "", "."):
            with self.subTest(name), self.assertRaises(UserError):
                duty.read_file(self.paths, name)
        link = agent_files(self.paths) / "atalho.txt"
        try:
            link.symlink_to(agent_files(self.paths).parent / "fora.txt")
        except OSError:
            self.skipTest("este sistema não deixa criar atalho")
        with self.assertRaises(UserError):
            duty.read_file(self.paths, "atalho.txt")

    def test_agente_da_versao_1_continua_valendo(self):
        self.add()
        path = agents.path_of(self.paths)
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in agents.NEW_FIELDS:
            del data["agents"][0][key]
        write(path, json.dumps({**data, "version": 1}))
        self.assertEqual(agents.get(self.paths, "vigia")["reserve"], "")
        self.assertIsNotNone(self.go())

    def test_horario_usa_o_relogio_do_aparelho_e_um_por_dia(self):
        zone = timezone(timedelta(hours=-3))
        self.add("manha", at="08:00")
        agent = agents.get(self.paths, "manha")
        self.assertEqual(agent["daily"], 1)
        due = agents.next_run(agent, NOW, (), zone)
        self.assertEqual(due, datetime(2026, 1, 3, 11, 0, tzinfo=UTC))  # já passou das 8 hoje
        late = due + timedelta(hours=5)  # desligado na hora: roda quando volta
        self.assertEqual(agents.next_run(agent, late, (), zone), late)

    def test_gatilhos_so_com_medida_de_verdade(self):
        self.assertEqual(active_events(Facts(), False), set())
        bad = Facts(battery_percent=9, charging=False, temperature_c=45.0, disk_free_mb=100,
                    mem_available_mb=50, mem_total_mb=4000)  # fmt: skip
        self.assertEqual(active_events(bad, True), set(agents.EVENTS))
        plugged = Facts(battery_percent=9, charging=True)
        self.assertEqual(active_events(plugged, False), set())


class RunTest(AgentCase):
    def test_roda_na_hora_leva_as_medidas_e_avisa(self):
        self.add()
        self.assertEqual(self.go(), (True, "tudo certo"))
        self.assertIn("DADOS\n--- aparelho ---\nbateria: 50%", self.asked[0])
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
            return "tarde", "grok"

        self.go(forced=True, answer=removed)
        self.assertEqual(agents.load(self.paths), {})

    def test_laco_roda_so_quem_esta_na_hora(self):
        self.add("um")
        self.add("dois")
        agents.switch(self.paths, "dois", False)
        ran = []
        duty.loop(
            self.paths, lambda name, _on: ran.append(name), LOGGER, sleep=lambda _s: None, rounds=1
        )
        self.assertEqual(ran, ["um"])

    def test_gatilho_so_acorda_quando_acontece(self):
        self.add("luz", event="bateria")
        self.assertIsNone(self.go("luz"))
        self.assertIsNone(self.go("luz", active={"calor"}))
        self.assertIsNotNone(self.go("luz", active={"bateria"}))
        self.assertIsNone(self.go("luz", active={"bateria"}))  # continua baixa: espera o intervalo
        looks, ran = [], []

        def events():
            looks.append(1)
            return {"bateria"}

        self.now += timedelta(hours=2)
        duty.loop(
            self.paths, lambda name, on: ran.append((name, on)), LOGGER, lambda _s: None, 3, events
        )
        self.assertEqual(len(looks), 1)  # medir a cada volta gastaria bateria à toa
        self.assertEqual(ran[0], ("luz", {"bateria"}))

    def test_falha_de_uma_fonte_e_dita_ao_modelo(self):
        self.add("site", sources=["pagina:https://exemplo.com/a", "agente:outro"])

        def closed(_url):
            raise UserError("HTTP 500")

        self.go("site", pagina=closed)
        self.assertIn("não consegui ler: HTTP 500", self.asked[0])
        self.assertIn("--- agente:outro ---\nnão consegui ler", self.asked[0])

    def test_dados_tem_tamanho_e_segredo_sai_mascarado(self):
        self.add("grande", sources=["arquivo:x.txt"])
        self.go("grande", arquivo=lambda _name: "sk-or-v1-" + "a" * 40 + "ç" * 60_000)
        self.assertLess(len(self.asked[0].encode()), duty.MAX_DATA_BYTES + 4000)
        self.assertNotIn("a" * 40, self.asked[0])

    def test_lembra_das_proprias_respostas_e_guarda_em_arquivo(self):
        self.add("memo", sources=["memoria"], save=True)
        self.go("memo")
        self.assertIn("ainda nenhuma", self.asked[0])
        self.now += timedelta(hours=2)
        self.go("memo")
        self.assertIn("tudo certo", self.asked[1])
        kept = list(agents.answers_folder(self.paths, "memo").glob("*.md"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(encoding="utf-8").count("tudo certo"), 2)
        self.assertEqual(agents.last_answer(self.paths, "memo"), "tudo certo")

    def test_disco_cheio_ao_guardar_nao_perde_a_resposta(self):
        self.add("memo", save=True)
        with mock.patch.object(duty, "_keep_answer", side_effect=OSError(28, "cheio")):
            self.assertEqual(self.go("memo"), (True, "tudo certo"))
        self.assertEqual(self.sent, [("memo", "tudo certo")])

    def test_arquivo_ruim_nao_derruba_o_laco(self):
        write(agents.path_of(self.paths), "x")
        duty.loop(self.paths, self.fail, LOGGER, sleep=lambda _s: None, rounds=2)


class CommandTest(AgentCase):
    def ryx(self, action, name="vigia", apply=False, yes=False, **extra):
        self.lines.clear()
        given = {"brain": "llama", "reserve": None, "every": 60, "template": "vigia", "task": "",
                 "daily": 0, "measures": False, "telegram": "nao", "allow": "sim", "at": "",
                 "event": "", "source": [], "save": "nao", **extra}  # fmt: skip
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
        with mock.patch.object(dialogue, "converse", return_value=found) as asked:
            code, out = self.ryx("once", apply=True, yes=True)
        self.assertEqual(code, 0)
        self.assertNotIn("\x1b", out)
        self.assertEqual(asked.call_args.args[1], "grok")
        self.assertEqual(asked.call_args.args[-1], duty.SYSTEM)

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

    def test_testar_nao_guarda_nada(self):
        found = mock.Mock(text="resposta de teste")
        with mock.patch.object(dialogue, "converse", return_value=found):
            self.assertIn("[simulação]", self.ryx("try", brain="grok")[1])
            _, out = self.ryx("try", brain="grok", apply=True, yes=True)
        self.assertIn("resposta de teste", out)
        self.assertIn("nada foi guardado", out)
        self.assertEqual(agents.load(self.paths), {})

    def test_editar_guarda_o_historico_e_ia_nova_pede_a_marca(self):
        self.add(telegram=False)
        self.go()
        empty = {"template": "", "brain": None, "every": 0, "telegram": "", "save": "",
                 "allow": "nao"}  # fmt: skip
        self.ryx("edit", apply=True, yes=True, **{**empty, "at": "08:30"})
        agent = agents.get(self.paths, "vigia")
        self.assertEqual((agent["at"], agent["daily"], len(agent["history"])), ("08:30", 1, 1))
        self.assertTrue(agent["share"])
        with self.assertRaisesRegex(UserError, "para fora do aparelho"):
            self.ryx("edit", **{**empty, "brain": "mesh"})
        self.ryx("edit", apply=True, yes=True, **{**empty, "brain": "mesh", "allow": "sim"})
        self.assertEqual(agents.get(self.paths, "vigia")["brain"], "mesh")

    def test_conta_que_nao_existe_e_recusada_ao_criar(self):
        with self.assertRaises(UserError):
            self.ryx("create", brain="conta:sumiu")


if __name__ == "__main__":
    unittest.main()
