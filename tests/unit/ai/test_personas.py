"""Bots de IA do Telegram (ADR-0023): quem fala, quanto fala e o que nunca sai."""

from __future__ import annotations

import argparse
import json
import logging
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from ryx.ai import personas
from ryx.ai.telegram import TelegramError
from ryx.core.outcome import UserError
from ryx.modules import bot as cli
from tests.helpers import IS_WINDOWS, make_ctx, write

TOKEN = "123456789:" + "A" * 35
OWNER, FRIEND, STRANGER = 10, 20, 30
LOGGER = logging.getLogger("ryx-test")


class FakeApi:
    def __init__(self, batches=()):
        self.sent, self.calls, self.batches = [], [], list(batches)

    def send(self, chat, text, buttons=None):
        self.sent.append((chat, text))

    def call(self, method, **params):
        self.calls.append(method)
        return {"username": "meu_bot"} if method == "getMe" else True

    def updates(self, offset, wait_s=0):
        found = self.batches.pop(0) if self.batches else []
        if isinstance(found, Exception):
            raise found
        return found


def message(person, text, number=1, **extra):
    sender = {"id": person, "is_bot": False, "first_name": f"Pessoa {person}"}
    body = {"chat": {"id": person, "type": "private"}, "from": sender, "text": text, **extra}
    return {"update_id": number, "message": body}


class PersonaCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.ctx, self.lines = make_ctx(Path(tmp.name))
        write(self.ctx.paths.config_dir / "config.toml", "")
        self.paths = self.ctx.paths
        self.api, self.asked = FakeApi(), []
        personas.add(self.paths, "ajuda", TOKEN, OWNER, "meu_bot")
        self.setup_bot(brain="llama", heavy=True, enabled=True)
        self.answer = lambda history: f"resposta a {history[-1]['content']}"
        self.bot = personas.PersonaBot(
            self.paths, "ajuda", self.api, self.think, lambda name: f"texto de {name}", LOGGER,
            spawn=lambda work: work(),
        )  # fmt: skip

    def setup_bot(self, **changes):
        return personas.configure(self.paths, "ajuda", changes)

    def think(self, item, history, system):
        self.asked.append((item["name"], history, system))
        return self.answer(history)

    def say(self, person, text, **extra):
        self.api.sent.clear()
        self.bot.handle(message(person, text, **extra))
        return [text for chat, text in self.api.sent if chat == person]

    def join(self, person=FRIEND):
        code = personas.invite(self.paths, "ajuda").partition("start=")[2]
        return self.say(person, f"/start {code}"), code


class TalkTest(PersonaCase):
    def test_dono_conversa_com_memoria_e_cada_pessoa_tem_a_sua(self):
        self.join()
        self.assertEqual(self.say(OWNER, "um"), ["resposta a um"])
        self.say(OWNER, "dois")
        self.assertEqual([x["content"] for x in self.asked[-1][1]], ["um", "resposta a um", "dois"])
        self.say(FRIEND, "três")
        self.assertEqual([x["content"] for x in self.asked[-1][1]], ["três"])
        self.say(OWNER, "/limpar")
        self.say(OWNER, "quatro")
        self.assertEqual(len(self.asked[-1][1]), 1)

    def test_estranho_nao_recebe_nada_nem_chega_ao_modelo(self):
        for text in ("oi", "/start", "/start codigo-errado", "/convidar", "/ajuda"):
            with self.subTest(text):
                self.assertEqual(self.say(STRANGER, text), [])
        self.assertEqual(self.asked, [])

    def test_grupo_outro_bot_e_mensagem_estranha_sao_ignorados(self):
        group = message(OWNER, "oi")
        group["message"]["chat"] = {"id": -5, "type": "group"}
        robot = message(OWNER, "oi")
        robot["message"]["from"]["is_bot"] = True
        for update in (group, robot, {"update_id": 1}, {"update_id": 1, "message": "x"},
                       message(OWNER, None), message(OWNER, "   ")):  # fmt: skip
            self.bot.handle(update)
        self.assertEqual((self.api.sent, self.asked), ([], []))

    def test_convite_vale_um_uso_e_um_dia(self):
        said, code = self.join()
        self.assertIn("Oi, Pessoa 20", said[0])
        self.assertEqual(self.say(STRANGER, f"/start {code}"), [])
        old = personas.invite(self.paths, "ajuda", now=lambda: 0.0).partition("start=")[2]
        self.assertEqual(self.say(STRANGER, f"/start {old}"), [])
        raw = personas.path_of(self.paths).read_text(encoding="utf-8")
        self.assertNotIn(code, raw)
        self.assertNotIn(old, raw)

    def test_dono_tira_o_convidado_e_ele_para_na_hora(self):
        self.join()
        self.assertIn("1. Pessoa 20", self.say(OWNER, "/convidados")[0])
        self.assertIn("número", self.say(OWNER, "/tirar 9")[0])
        self.say(OWNER, "/tirar 1")
        self.assertEqual(self.say(FRIEND, "oi"), [])
        self.assertEqual(self.say(FRIEND, "/convidar"), [])

    def test_convidado_nao_ganha_comando_de_dono(self):
        self.join()
        for text in ("/convidar", "/convidados", "/tirar 1"):
            self.assertEqual(self.say(FRIEND, text), [personas.HELP])

    def test_teto_do_bot_e_do_convidado(self):
        self.setup_bot(daily=3, guest_daily=1)
        self.join()
        self.assertIn("resposta", self.say(FRIEND, "a")[0])
        self.assertIn("já usou", self.say(FRIEND, "b")[0])
        self.say(OWNER, "c")
        self.say(OWNER, "d")
        self.assertIn("meu limite", self.say(OWNER, "e")[0])
        tomorrow = datetime(2100, 1, 1, tzinfo=UTC)
        with mock.patch.object(personas, "utcnow", lambda: tomorrow):
            self.assertIn("resposta", self.say(FRIEND, "f")[0])

    def test_falha_do_modelo_so_mostra_o_motivo_ao_dono(self):
        self.join()

        def broken(_history):
            raise UserError("conta:segredo chegou ao teto")

        self.answer = broken
        self.assertIn("conta:segredo", self.say(OWNER, "oi")[0])
        self.assertEqual(self.say(FRIEND, "oi"), ["Não consegui agora."])
        self.answer = lambda _history: "voltei"
        self.assertEqual(self.say(OWNER, "de novo"), ["voltei"])  # não ficou preso como ocupado
        self.assertEqual(len(self.asked[-1][1]), 1)  # pergunta sem resposta não entra na conversa

    def test_uma_resposta_por_vez_para_cada_pessoa(self):
        waiting = []
        self.bot._spawn = waiting.append
        self.say(OWNER, "um")
        self.assertIn("Ainda estou", self.say(OWNER, "dois")[0])
        waiting.pop()()
        self.say(OWNER, "três")
        self.assertEqual(len(waiting), 1)

    def test_jeito_instrucoes_e_arquivo_entram_no_pedido(self):
        self.setup_bot(style="atendente", text="Chame de senhor.", file="loja.txt")
        self.say(OWNER, "oi")
        system = self.asked[-1][2]
        for part in ("clientes", "Chame de senhor.", "texto de loja.txt", "não executa comandos"):
            self.assertIn(part, system)

    def test_segredo_na_resposta_sai_mascarado(self):
        self.answer = lambda _history: "a chave é sk-or-v1-" + "b" * 40
        self.assertNotIn("b" * 40, self.say(OWNER, "oi")[0])


class StoreTest(PersonaCase):
    def test_visao_geral_nao_leva_token_nem_id(self):
        self.join()
        text = json.dumps(personas.overview(self.paths))
        self.assertNotIn(TOKEN, text)
        self.assertNotIn(str(OWNER) + ",", text)
        self.assertIn("Pessoa 20", text)

    def test_arquivo_so_do_usuario_e_estragado_sem_citar(self):
        path = personas.path_of(self.paths)
        if not IS_WINDOWS:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        data = json.loads(path.read_text(encoding="utf-8"))
        for broken in (
            {**data, "version": 9},
            {**data, "bots": [{**data["bots"][0], "owner": "10"}]},
            {**data, "bots": [{**data["bots"][0], "brain": "--apply"}]},
            {**data, "bots": [{**data["bots"][0], "daily": 0}]},
            {**data, "bots": [{**data["bots"][0], "guests": [1]}]},
        ):
            write(path, json.dumps(broken))
            with self.assertRaises(UserError) as caught:
                personas.load(self.paths)
            self.assertNotIn(TOKEN, str(caught.exception))

    def test_recusa_nome_token_repetido_e_configuracao_ruim(self):
        with self.assertRaisesRegex(UserError, "token já é"):
            personas.add(self.paths, "outro", TOKEN, OWNER, "x")
        for name in ("ajuda", "../x", "A", ""):
            with self.subTest(name), self.assertRaises(UserError):
                personas.refuse_new(self.paths, name)
        for change in ({"brain": "", "enabled": True}, {"reserve": "llama"}, {"style": "x"},
                       {"text": "x" * 2001}, {"daily": 0}, {"token": "x"}):  # fmt: skip
            with self.subTest(change), self.assertRaises(UserError):
                self.setup_bot(**change)


class FleetTest(PersonaCase):
    def test_liga_desliga_e_troca_conforme_a_configuracao(self):
        class Quiet:
            def __init__(self, item):
                self.name = item["name"]

            def run(self, stop):
                stop.wait(5)

        fleet = personas.Fleet(self.paths, Quiet, LOGGER)
        self.addCleanup(fleet.stop)
        self.assertEqual(fleet.refresh(), ["ajuda"])
        first = fleet._running["ajuda"][1]
        self.assertEqual(fleet.refresh(), ["ajuda"])
        self.assertIs(fleet._running["ajuda"][1], first)
        self.setup_bot(enabled=False)
        self.assertEqual(fleet.refresh(), [])
        self.assertTrue(first.is_set())
        write(personas.path_of(self.paths), "x")
        self.assertEqual(fleet.refresh(), [])

    def test_bot_que_morreu_volta(self):
        class Dies:
            def __init__(self, _item):
                pass

            def run(self, _stop):
                return

        fleet = personas.Fleet(self.paths, Dies, LOGGER)
        fleet.refresh()
        old = fleet._running["ajuda"][2]
        old.join(5)
        fleet.refresh()
        self.assertIsNot(fleet._running["ajuda"][2], old)

    def test_sem_rede_espera_e_volta_a_atender_sem_repetir(self):
        stop, waits = threading.Event(), []
        self.api.batches = [
            TelegramError("sem resposta"),
            TelegramError("calma", 429, 7),
            [message(OWNER, "oi", 5)],
        ]
        real = self.api.updates

        def updates(offset, wait_s=0):
            if not self.api.batches:
                self.offset = offset
                stop.set()
            return real(offset, wait_s)

        self.api.updates = updates
        with mock.patch.object(stop, "wait", waits.append):
            self.bot.run(stop)
        self.assertEqual(waits, [2, 7])
        self.assertEqual(self.offset, 6)
        self.assertEqual(len(self.asked), 1)


class CommandTest(PersonaCase):
    def ryx(self, action, apply=True, yes=True, **given):
        self.lines.clear()
        names = ("style", "text", "file", "brain", "reserve", "daily", "guest_daily", "power")
        shape = {**dict.fromkeys(names), "allow": "nao", **given}
        args = argparse.Namespace(action=action, name="ajuda", apply=apply, yes=yes, **shape)
        return cli.run(args, self.ctx), "\n".join(self.lines)

    def test_ia_nova_pede_liberacao_e_marca_so_o_que_precisa(self):
        with self.assertRaisesRegex(UserError, "--allow sim"):
            self.ryx("edit", brain="mesh")
        self.assertIn("[simulação]", self.ryx("edit", brain="mesh", allow="sim", yes=False)[1])
        self.assertEqual(personas.get(self.paths, "ajuda")["brain"], "llama")
        self.ryx("edit", brain="mesh", allow="sim")
        item = personas.get(self.paths, "ajuda")
        self.assertEqual((item["brain"], item["share"], item["heavy"]), ("mesh", True, False))
        self.ryx("edit", daily=5)
        self.assertEqual(personas.get(self.paths, "ajuda")["daily"], 5)

    def test_listar_convidar_e_apagar_sem_mostrar_o_token(self):
        out = "".join(self.ryx(action)[1] for action in ("list", "styles", "invite"))
        self.assertIn("https://t.me/meu_bot?start=", out)
        self.assertNotIn(TOKEN, out)
        self.ryx("drop")
        self.assertEqual(personas.load(self.paths), {})


if __name__ == "__main__":
    unittest.main()
