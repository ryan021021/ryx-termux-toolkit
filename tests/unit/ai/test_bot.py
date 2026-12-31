"""Bot do Telegram (ADR-0015), com um servidor falso da API em 127.0.0.1. Telegram real: NOT RUN."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from ryx.ai import bot
from ryx.ai.telegram import MAX_TEXT, Telegram, TelegramError
from ryx.core.logger import redact
from ryx.core.outcome import UserError
from ryx.dashboard import control_bot
from ryx.dashboard.service import Service
from ryx.host import device, hosting, services
from ryx.modules import bot as cli
from tests.helpers import IS_WINDOWS, make_ctx, write
from tests.unit.host.test_services import FakeSv

TOKEN = "123456789:" + "A" * 35  # noqa: S105 - inventado
OWNER, STRANGER = 42, 666


def message(text, person=OWNER, chat=None, kind="private", is_bot=False):
    return {
        "update_id": 1,
        "message": {
            "from": {"id": person, "is_bot": is_bot},
            "chat": {"id": person if chat is None else chat, "type": kind},
            "text": text,
        },
    }


def press(data, person=OWNER, chat=OWNER):
    return {
        "update_id": 2,
        "callback_query": {
            "id": "q1",
            "from": {"id": person, "is_bot": False},
            "message": {"chat": {"id": chat, "type": "private"}},
            "data": data,
        },
    }


class FakeApi:
    """No lugar de `Telegram`: guarda o que sairia e entrega lotes prontos."""

    def __init__(self, batches=()):
        self.sent, self.calls, self.offsets, self.batches = [], [], [], list(batches)

    def send(self, chat, text, buttons=None):
        self.sent.append((chat, text, buttons))

    def call(self, method, **params):
        self.calls.append((method, params))

    def updates(self, offset, _wait=0):
        self.offsets.append(offset)
        item = self.batches.pop(0) if self.batches else KeyboardInterrupt()
        if isinstance(item, BaseException):
            raise item
        return item


@unittest.skipIf(IS_WINDOWS, "runit só existe no Termux")
class BotCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.ctx, _ = make_ctx(root, termux=True)
        prefix = root / "usr"
        (prefix / "var" / "service").mkdir(parents=True)
        self.sv = FakeSv(prefix / "var" / "service")
        self.unit = services.Runit(prefix, self.sv, which=lambda c: c, sleep=lambda _s: None)
        self.unit.create("site", ["/bin/true"], prefix)
        for patch in (
            mock.patch.object(hosting, "runit", lambda _c, _s=None: self.unit),
            mock.patch.object(device, "battery_tip", return_value=""),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.now, self.naps, self.api = 0.0, [], FakeApi()
        env = {"RYX_RESOURCES": os.environ.get("RYX_RESOURCES", "")}
        self.bot = control_bot.Bot(
            self.api,
            OWNER,
            Service(self.ctx, env),
            self.ctx.logger,
            clock=lambda: self.now,
            sleep=self.naps.append,
        )

    def say(self, text):
        self.bot.handle(message(text))
        return self.api.sent[-1]

    def ask(self, text="/ligar site"):
        """Pede e devolve os dados dos botões (sim, não)."""
        return [data for _label, data in self.say(text)[2][0]]


class OwnerTest(BotCase):
    def test_so_o_dono_em_conversa_particular(self):
        yes, _ = self.ask()
        before = len(self.api.sent)
        for update in (
            message("/estado", STRANGER),
            message("/estado", OWNER, chat=-5, kind="group"),
            message("/estado", OWNER, is_bot=True),
            press(yes, STRANGER),
            press(yes, OWNER, chat=-5),
            press(yes, STRANGER, chat=STRANGER),
            {"update_id": 3},
            {"update_id": 4, "message": "x"},
            {"update_id": 5, "message": {"from": {"id": True}, "chat": {}}},
            {"update_id": 6, "callback_query": {"from": {"id": OWNER}, "data": yes}},
        ):
            with self.subTest(update):
                self.bot.handle(update)
                self.assertEqual((len(self.api.sent), self.sv.up), (before, {}))
        self.bot.handle(press(yes))  # a tentativa do estranho não gastou a confirmação do dono
        self.assertEqual(list(self.sv.up), ["site"])

    def test_texto_solto_nunca_vira_comando(self):
        for text in (
            "ligar site",
            "rm -rf ~",
            "$(id)",
            "",
            None,
            "/x",
            "/ligar",
            "/ligar site; id",
        ):
            with self.subTest(text):
                self.say(text)
        self.assertEqual(self.sv.up, {})
        self.assertIn("diga o nome", self.say("/registro ../../etc/passwd")[1])


class BrainTest(BotCase):
    """A IA do bot recebe texto e devolve texto: nada do que ela escreve vira ordem."""

    def setUp(self):
        super().setUp()
        write(self.ctx.paths.config_dir / "config.toml", "")
        self.bot._spawn = lambda work: work()
        self.replies, self.talks = ["/parar site"], []

        def converse(_ctx, _name, sent, *_rest):
            self.talks.append([item["content"] for item in sent])
            found = self.replies.pop(0) if self.replies else "ok"
            if isinstance(found, Exception):
                raise found
            return mock.Mock(text=found)

        patch = mock.patch.object(control_bot.dialogue, "converse", converse)
        patch.start()
        self.addCleanup(patch.stop)

    def on(self, daily=10):
        bot.save_ai(self.ctx.paths, "grok", True, False, daily)

    def test_desligada_nao_pergunta_a_ninguem(self):
        self.say("oi")
        self.assertEqual(self.talks, [])

    def test_resposta_com_comando_e_so_texto(self):
        self.on()
        self.unit.act("site", "start")
        _chat, text, buttons = self.say("o que eu faço?")
        self.assertEqual((text, buttons), ("/parar site", None))
        self.assertEqual(list(self.sv.up), ["site"])

    def test_lembra_da_conversa_e_esquece_quando_mandam(self):
        self.on()
        self.say("um")
        self.say("dois")
        self.assertEqual(self.talks[-1], ["um", "/parar site", "dois"])
        self.say("/limpar")
        self.say("tres")
        self.assertEqual(self.talks[-1], ["tres"])

    def test_teto_do_dia_e_uma_por_vez(self):
        self.on(daily=2)
        waiting = []
        self.bot._spawn = waiting.append
        self.bot.handle(message("um"))
        self.assertIn("respondendo a anterior", self.say("dois")[1])
        waiting.pop()()
        self.bot.handle(message("tres"))
        waiting.pop()()
        self.assertIn("teto de 2", self.say("quatro")[1])
        self.assertEqual(len(self.talks), 2)

    def test_falha_avisa_e_solta_a_vez(self):
        self.on()
        self.replies = [UserError("sem chave"), RuntimeError("detalhe interno")]
        self.assertIn("sem chave", self.say("um")[1])
        self.bot.handle(message("dois"))
        self.assertNotIn("detalhe", self.api.sent[-1][1])
        self.assertEqual(self.say("tres")[1], "ok")

    def test_estranho_nao_gasta_a_ia(self):
        self.on()
        self.bot.handle(message("oi", STRANGER))
        self.assertEqual((self.talks, self.api.sent), ([], []))


class ReadTest(BotCase):
    def test_estado_servicos_registro_e_tarefas(self):
        self.assertIn("Serviços no ar: 0 de 1", self.say("/estado")[1])
        _, text, buttons = self.say("/servicos@meu_bot")
        self.assertEqual(text, "site: parado (só à mão)")
        self.assertEqual([data for _l, data in buttons[0]], ["ligar:site", "registro:site"])
        self.assertIn("ainda não gravou", self.say("/registro site")[1])
        write(self.unit.logs / "site" / "current", "2026 oi\n2026 token=abcdef\n")
        found = self.say("/registro site")[1]
        self.assertIn("oi", found)
        self.assertNotIn("abcdef", found)
        self.assertEqual(self.say("/tarefas")[1], "Nenhuma tarefa.")

    def test_nao_medido_aparece_como_desconhecido(self):
        with mock.patch(
            "ryx.dashboard.service.readings.measure_node",
            return_value={
                "battery_percent": None,
                "charging": None,
                "temperature_c": None,
                "mem_available_mb": 0,
                "disk_free_mb": 9,
            },
        ):
            found = self.say("/estado")[1]
        self.assertIn("Bateria: desconhecido\n", found)
        self.assertIn("Memória livre: 0 MB", found)

    def test_modulo_server_desligado_fecha_tambem_no_bot(self):
        write(self.ctx.paths.config_dir / "modules.toml", "[modules]\nserver = false\n")
        for text in ("/servicos", "/ligar site", "/registro site"):
            with self.subTest(text):
                self.assertIn("desligado", self.say(text)[1])


class ChangeTest(BotCase):
    def test_so_muda_depois_do_sim_e_uma_vez(self):
        yes, _ = self.ask()
        self.assertEqual(self.sv.up, {})
        self.bot.handle(press(yes))
        self.assertEqual(list(self.sv.up), ["site"])
        self.assertIn("answerCallbackQuery", [m for m, _ in self.api.calls])
        pid = self.sv.up["site"]
        self.bot.handle(press(yes))
        self.assertIn("nada mudou", self.api.sent[-1][1])
        self.assertEqual(self.sv.up["site"], pid)

    def test_nao_prazo_e_bot_religado_nao_mudam_nada(self):
        yes, no = self.ask()
        self.bot.handle(press(no))
        self.bot.handle(press(yes))
        late, _ = self.ask()
        self.now += control_bot.CONFIRM_S
        self.bot.handle(press(late))
        self.bot.handle(press("sim:" + "0" * 16))
        self.assertEqual(self.sv.up, {})

    def test_servico_que_mudou_depois_do_pedido_nao_e_tocado(self):
        yes, _ = self.ask("/ligar site")
        self.unit.act("site", "enable")
        self.bot.handle(press(yes))
        self.assertIn("mudou depois", self.api.sent[-1][1])
        self.assertEqual(self.sv.up, {})

    def test_avisa_o_efeito_e_nao_para_a_si_mesmo(self):
        self.unit.act("site", "enable")
        self.unit.act("site", "start")
        self.assertIn("Atenção", self.say("/parar site")[1])
        self.sv.up["site"] = os.getpid()
        self.assertIn("sou eu", self.say("/parar site")[1])
        self.assertEqual([d for _l, d in self.say("/servicos")[2][0]], ["registro:site"])

    def test_pedidos_pendentes_tem_teto(self):
        for _ in range(control_bot.MAX_PENDING + 5):
            self.ask()
        self.assertEqual(len(self.bot._pending), control_bot.MAX_PENDING)

    def test_falha_ao_responder_nao_derruba_nem_repete(self):
        yes, _ = self.ask()
        with mock.patch.object(self.api, "call", side_effect=TelegramError("velho")):
            self.bot.handle(press(yes))
        self.assertEqual(list(self.sv.up), ["site"])
        with mock.patch.object(self.api, "send", side_effect=TelegramError("sem rede")):
            self.bot.handle(message("/estado"))


class WatchTest(BotCase):
    def look(self, state=services.RUNNING, pid=10, seconds=100, name="site"):
        item = services.ServiceInfo(name, state, True, pid, seconds, True, "")
        self.now += control_bot.WATCH_S
        before = len(self.api.sent)
        with mock.patch.object(self.bot.service, "service_states", return_value=[item]):
            self.bot.watch()
        return [text for _chat, text, _b in self.api.sent[before:]]

    def test_avisa_queda_uma_vez_e_a_volta(self):
        self.assertEqual(self.look(), [])
        self.assertIn("caiu", self.look(services.FAILING, None)[0])
        self.assertEqual(self.look(services.FAILING, None), [])
        self.assertEqual(self.look(pid=11, seconds=3), [])  # acabou de subir: ainda não conta
        self.assertIn("voltou", self.look(pid=11)[0])
        self.assertEqual(self.look(pid=11), [])
        self.assertEqual(self.look(services.FAILING, None), [])  # dentro da mesma hora
        self.now += control_bot.ALERT_GAP_S
        self.assertIn("caiu", self.look(services.FAILING, None)[0])

    def test_queda_entre_duas_olhadas_e_parada(self):
        self.look()
        self.assertIn("já está de pé", self.look(pid=99)[0])
        self.now += control_bot.ALERT_GAP_S
        self.assertIn("parou", self.look(services.STOPPED, None)[0])

    def test_nao_avisa_o_que_nao_e_queda(self):
        self.assertEqual(self.look(services.STOPPED, None), [])
        self.assertEqual(self.look(services.UNKNOWN, None), [])
        self.assertEqual(self.look(services.FAILING, os.getpid()), [])

    def test_ordem_do_dono_nao_vira_aviso(self):
        self.unit.act("site", "start")
        self.bot.watch()
        yes, _ = self.ask("/parar site")
        self.bot.handle(press(yes))
        before = len(self.api.sent)
        self.now += control_bot.WATCH_S
        self.bot.watch()
        self.assertEqual(len(self.api.sent), before)

    def test_sem_rede_tenta_avisar_de_novo_e_respeita_o_intervalo(self):
        self.look()
        with mock.patch.object(self.api, "send", side_effect=TelegramError("x")):
            self.look(services.STOPPED, None)
        self.assertIn("parou", self.look(services.STOPPED, None)[0])
        with mock.patch.object(self.bot.service, "service_states") as states:
            self.bot.watch()
        states.assert_not_called()

    def test_modulo_desligado_ou_erro_nao_derruba(self):
        for error in (UserError("desligado"), ValueError("x")):
            self.now += control_bot.WATCH_S
            with mock.patch.object(self.bot.service, "service_states", side_effect=error):
                self.bot.watch()
        self.assertEqual(self.api.sent, [])


class LoopTest(BotCase):
    def run_with(self, *batches):
        self.api.batches = list(batches)
        with self.assertRaises(KeyboardInterrupt):
            self.bot.run()

    def test_confirma_o_que_leu_e_segue(self):
        first = {**message("/ajuda"), "update_id": 7}
        broken = {"update_id": 9, "message": {"from": {}, "chat": 3}}
        self.run_with([first, broken], [])
        self.assertEqual(self.api.offsets, [None, 10, 10])
        self.assertEqual(len(self.api.sent), 1)

    def test_sem_rede_espera_cada_vez_mais_com_teto(self):
        self.run_with(*[TelegramError("x")] * 10, [], TelegramError("x"))
        self.assertEqual(self.naps[:4], [2, 4, 8, 16])
        self.assertEqual((self.naps[9], self.naps[10]), (300, 2))

    def test_limite_do_telegram_e_token_revogado(self):
        self.run_with(
            TelegramError("x", 429, 33), TelegramError("x", 429, 10**9), TelegramError("x", 401)
        )
        self.assertEqual(self.naps, [33, 300, 300])


class PairTest(unittest.TestCase):
    def test_so_o_codigo_certo_em_conversa_particular(self):
        api = FakeApi(
            [
                [{**message("/start errado", STRANGER), "update_id": 3}],
                [
                    {**message("/start abc", STRANGER, chat=-1, kind="group"), "update_id": 4},
                    {**message("/start abc"), "update_id": 5},
                    {**message("/start abc", STRANGER), "update_id": 6},
                ],
                [],
            ]
        )
        self.assertEqual(bot.pair(api, "abc"), OWNER)
        self.assertEqual(api.offsets, [None, 4, 6])

    def test_prazo(self):
        times = iter([0, 1, bot.PAIR_S + 1])
        with self.assertRaisesRegex(UserError, "nada foi gravado"):
            bot.pair(FakeApi([[]]), "abc", clock=lambda: next(times))


class SecretTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx, self.lines = make_ctx(Path(tmp.name))
        self.path = bot.secret_path(self.ctx.paths)

    def run_cli(self, action, apply=False, yes=False):
        return cli.run(mock.Mock(action=action, apply=apply, yes=yes), self.ctx)

    def test_guarda_so_para_o_dono_e_fora_do_backup(self):
        bot.save(self.ctx.paths, TOKEN, OWNER, "meu_bot")
        self.assertEqual(bot.load(self.ctx.paths)["owner"], OWNER)
        if not IS_WINDOWS:
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(self.ctx.paths.config_dir, self.path.parents)
        self.assertNotEqual(self.path, self.ctx.paths.state_file)

    def test_status_e_arquivo_ruim_nunca_mostram_o_token(self):
        bot.save(self.ctx.paths, TOKEN, OWNER, "meu_bot")
        self.run_cli("status")
        write(self.path, json.dumps({"version": 1, "token": TOKEN, "owner": "x"}))
        with self.assertRaises(UserError) as caught:
            self.run_cli("status")
        self.assertNotIn(TOKEN, "\n".join(self.lines) + str(caught.exception))

    def test_sem_apply_e_yes_nada_acontece(self):
        with mock.patch("getpass.getpass") as asked:
            self.run_cli("setup")
            self.run_cli("setup", apply=True)
        asked.assert_not_called()
        bot.save(self.ctx.paths, TOKEN, OWNER, "meu_bot")
        self.run_cli("remove", apply=True)
        self.assertTrue(self.path.exists())
        self.run_cli("remove", apply=True, yes=True)
        self.assertFalse(self.path.exists())

    def test_ia_do_bot_so_liga_com_a_marca_e_a_confirmacao(self):
        def brain(adapter, allow="sim", daily=100, apply=True, yes=True):
            args = mock.Mock(
                action="brain", adapter=adapter, allow=allow, daily=daily, apply=apply, yes=yes
            )
            return cli.run(args, self.ctx)

        for bad in ({"allow": "nao"}, {"daily": 0}, {"daily": bot.MAX_AI_DAILY + 1}):
            with self.subTest(bad), self.assertRaises(UserError):
                brain("grok", **bad)
        brain("grok", yes=False)
        self.assertIsNone(bot.load_ai(self.ctx.paths))
        brain("grok")
        found = bot.load_ai(self.ctx.paths)
        self.assertEqual((found["adapter"], found["share"], found["heavy"]), ("grok", True, False))
        brain("llama")
        self.assertFalse(bot.load_ai(self.ctx.paths)["share"])
        brain("off")
        self.assertIsNone(bot.load_ai(self.ctx.paths))
        write(bot.ai_path(self.ctx.paths), '{"adapter": "outro"}')
        with self.assertRaisesRegex(UserError, "ilegível"):
            bot.load_ai(self.ctx.paths)

    def test_setup_exige_terminal_e_run_exige_setup(self):
        with mock.patch("sys.stdin.isatty", return_value=False):
            with self.assertRaisesRegex(UserError, "terminal"):
                self.run_cli("setup", apply=True, yes=True)
        with self.assertRaisesRegex(UserError, "nenhum bot configurado"):
            self.run_cli("run")

    def test_setup_completo_grava_o_dono_e_nao_imprime_o_token(self):
        api = FakeApi()
        api.call = lambda _method, **_p: {"username": "meu_bot"}
        with (
            mock.patch("sys.stdin.isatty", return_value=True),
            mock.patch("getpass.getpass", return_value=f" {TOKEN}\n"),
            mock.patch("ryx.ai.telegram.Telegram", return_value=api),
            mock.patch("ryx.ai.bot.pair", return_value=OWNER),
        ):
            self.assertEqual(self.run_cli("setup", apply=True, yes=True), 0)
        self.assertEqual(bot.load(self.ctx.paths)["owner"], OWNER)
        self.assertEqual(api.sent[0][0], OWNER)
        self.assertNotIn(TOKEN, "\n".join(self.lines))

    def test_log_mascara_o_token_ate_dentro_do_endereco(self):
        self.assertNotIn("AAAA", redact(f"erro em https://api.telegram.org/bot{TOKEN}/getMe"))


class HttpTest(unittest.TestCase):
    """O cliente de verdade contra um servidor HTTP de verdade, na própria máquina."""

    def setUp(self):
        test = self
        self.answer = (200, b'{"ok": true, "result": []}', {})
        self.seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                test.seen.append((self.path, json.loads(body)))
                status, raw, headers = test.answer
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST

            def log_message(self, *_args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        patch = mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1"})
        patch.start()
        self.addCleanup(patch.stop)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.api = Telegram(TOKEN, self.url)

    def refuse(self, status=200, raw=b"", headers=None):
        self.answer = (status, raw, headers or {})
        with self.assertRaises(TelegramError) as caught:
            self.api.updates(5, 0)
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)
        return caught.exception

    def test_pedido_e_texto_puro(self):
        self.answer = (
            200,
            b'{"ok": true, "result": [{"update_id": 5}, 3, {"update_id": "x"}]}',
            {},
        )
        self.assertEqual(self.api.updates(5, 0), [{"update_id": 5}])
        path, body = self.seen[0]
        self.assertEqual((path, body["offset"]), (f"/bot{TOKEN}/getUpdates", 5))
        self.api.send(OWNER, "*x*" + "a" * 9000, [[("Sim", "sim:1")]])
        body = self.seen[1][1]
        self.assertNotIn("parse_mode", body)
        self.assertLessEqual(len(body["text"]), MAX_TEXT + 1)
        self.assertEqual(
            body["reply_markup"]["inline_keyboard"], [[{"text": "Sim", "callback_data": "sim:1"}]]
        )

    def test_erros_viram_telegramerror_sem_o_token(self):
        limit = b'{"ok": false, "description": "Too Many", "parameters": {"retry_after": 7}}'
        self.assertEqual(self.refuse(429, limit).retry_after, 7)
        self.assertEqual(
            self.refuse(401, b'{"ok": false, "description": "Unauthorized"}').code, 401
        )
        self.refuse(502, b"<html>")
        self.refuse(200, b"[]")
        self.refuse(200, b'{"ok": true, "result": 3}')
        echo = json.dumps({"ok": False, "description": f"/bot{TOKEN}/x"}).encode()
        self.refuse(400, echo)

    def test_nao_segue_redirecionamento(self):
        self.refuse(302, b"", {"Location": f"{self.url}/outro"})
        self.assertEqual(len(self.seen), 1)

    def test_sem_servidor_e_token_torto(self):
        api = Telegram(TOKEN, "http://127.0.0.1:1")
        with self.assertRaisesRegex(TelegramError, "sem resposta"):
            api.updates(None, 0)
        for bad in ("", "abc", TOKEN + "/../x", TOKEN + "\n", "1:2"):
            with self.subTest(bad), self.assertRaises(TelegramError):
                Telegram(bad)


if __name__ == "__main__":
    unittest.main()
