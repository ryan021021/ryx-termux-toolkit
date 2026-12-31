"""Login dentro do painel (ADR-0020 e 0023): a volta do provedor, a chave e o token de bot."""

from __future__ import annotations

import json
import time
import unittest
from dataclasses import replace
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from ryx.ai import accounts, bot, personas
from ryx.ai.telegram import TelegramError
from ryx.modules import server as server_module
from ryx.network import joining, mesh
from ryx.network.invite import make_code
from tests.security.test_panel_http import PanelServerCase
from tests.unit.ai.test_accounts import KEY, MODELS
from tests.unit.ai.test_providers import FakeServer
from tests.unit.network.test_invite import card

TOKEN = "123456789:" + "A" * 35


class LoginCase(PanelServerCase):
    def setUp(self):
        super().setUp()
        self.site = FakeServer()
        self.addCleanup(self.site.close)
        self.site.routes = {"/v1/models": (200, MODELS), "/v1/auth/keys": (200, {"key": KEY})}
        here = replace(accounts.PROVIDERS["openrouter"], url=f"{self.site.url}/v1")
        patch = mock.patch.object(accounts, "PROVIDERS", {**accounts.PROVIDERS, "openrouter": here})
        patch.start()
        self.addCleanup(patch.stop)
        self.paths = self.ctx.paths

    def order(self, path, data, **extra):
        status, _, body = self.post(data, path=path, **extra)
        self.assertNotIn(KEY.encode(), body)
        self.assertNotIn(TOKEN.encode(), body)
        return status, json.loads(body)

    def start(self):
        status, body = self.order("/api/accounts/login", {"provider": "openrouter", "name": ""})
        self.assertEqual(status, 200, body)
        return {k: v[0] for k, v in parse_qs(urlsplit(body["url"]).query).items()}

    def back(self, query, host=None):
        headers = {"Host": host or f"localhost:{self.port}"}
        return self.ask("GET", f"/entrar?{query}", headers=headers, session=False)


class AccountLoginTest(LoginCase):
    def test_ida_e_volta_guarda_a_conta_e_leva_ao_painel(self):
        query = self.start()
        self.assertEqual(query["callback_url"], f"http://localhost:{self.port}/entrar")
        status, headers, body = self.back(f"code=codigo-certo&state={query['state']}")
        self.assertEqual((status, body), (303, b""))
        self.assertEqual(headers["Location"], f"http://127.0.0.1:{self.port}/painel#contas")
        self.assertNotIn("Set-Cookie", headers)  # a volta não dá sessão a ninguém
        self.assertEqual(accounts.get(self.paths, "openrouter").key, KEY)
        self.assertEqual(self.back(f"code=codigo-certo&state={query['state']}")[0], 409)

    def test_volta_sem_login_aberto_ou_com_estado_falso(self):
        self.assertEqual(self.back("code=codigo-certo&state=x")[0], 409)
        query = self.start()
        for bad in ("code=codigo-certo&state=errado", f"state={query['state']}", "",
                    "code=codigo-certo&state=%ff"):  # fmt: skip
            with self.subTest(bad):
                self.assertIn(self.back(bad)[0], (400, 409))
        self.assertEqual(accounts.load(self.paths), {})
        self.assertEqual(self.site.seen, [])
        self.assertEqual(self.back(f"code=codigo-certo&state={query['state']}")[0], 303)

    def test_quem_assina_a_volta_tem_de_ser_o_servico(self):
        door = replace(accounts.DOORS["openrouter"], issuer="https://certo.example")
        with mock.patch.object(accounts, "DOORS", {**accounts.DOORS, "openrouter": door}):
            for extra in ("", "&iss=https%3A%2F%2Fmau.example"):
                query = self.start()
                found = self.back(f"code=codigo-certo&state={query['state']}{extra}")
                self.assertEqual(found[0], 409, extra)
            self.assertEqual((self.site.seen, accounts.load(self.paths)), ([], {}))
            query = self.start()
            good = f"code=codigo-certo&state={query['state']}&iss=https%3A%2F%2Fcerto.example"
            self.assertEqual(self.back(good)[0], 303)

    def test_no_app_o_navegador_so_ouve_que_deu_certo(self):
        agent = {"User-Agent": "Mozilla/5.0 (Linux; Android 16) KrakenApp/1"}
        data = {"provider": "openrouter", "name": ""}
        status, body = self.order("/api/accounts/login", data, headers=agent)
        self.assertEqual(status, 200, body)
        state = parse_qs(urlsplit(body["url"]).query)["state"][0]
        status, headers, text = self.back(f"code=codigo-certo&state={state}")
        self.assertEqual(status, 200)
        self.assertIn("voltar para o app", text.decode())
        self.assertNotIn("Set-Cookie", headers)
        self.assertNotIn(KEY, text.decode())

    def test_login_vence_em_dez_minutos(self):
        query = self.start()
        real = self.server.service._clock
        self.server.service._clock = lambda: real() + accounts.LOGIN_S + 1
        self.assertEqual(self.back(f"code=codigo-certo&state={query['state']}")[0], 409)
        self.assertEqual(self.site.seen, [])

    def test_volta_so_por_este_endereco_e_so_nesse_caminho(self):
        query = self.start()
        for host in ("evil.com", "localhost", f"localhost.evil.com:{self.port}"):
            with self.subTest(host):
                found = self.back(f"code=codigo-certo&state={query['state']}", host)
                self.assertEqual(found[0], 403)
        for path in ("/", "/api/accounts", "/entrar/x"):
            found = self.ask("GET", path, headers={"Host": f"localhost:{self.port}"})
            self.assertEqual(found[0], 403, path)

    def test_codigo_recusado_pelo_provedor_nao_grava(self):
        self.site.routes["/v1/auth/keys"] = (403, {"error": KEY})
        query = self.start()
        status, _, body = self.back(f"code=codigo-errado&state={query['state']}")
        self.assertEqual(status, 409)
        self.assertNotIn(KEY.encode(), body)
        self.assertEqual(accounts.load(self.paths), {})

    def test_colar_a_chave_liga_e_ela_nunca_volta(self):
        data = {"provider": "openrouter", "name": "casa", "url": "", "key": KEY, "model": ""}
        self.assertEqual(self.order("/api/accounts/connect", data)[1]["model"], "bom/gratis:free")
        _, _, body = self.ask("GET", "/api/accounts")
        self.assertNotIn(KEY.encode(), body)
        self.assertEqual(json.loads(body)["items"][0]["brain"], "conta:casa")
        self.site.routes["/v1/models"] = (401, {})
        status, body = self.order("/api/accounts/connect", {**data, "name": "outra"})
        self.assertEqual(status, 409, body)
        self.assertEqual(list(accounts.load(self.paths)), ["casa"])

    def test_sem_modelo_gratis_a_pessoa_escolhe(self):
        paid = [item for item in MODELS["data"] if isinstance(item, dict)][:1]
        self.site.routes["/v1/models"] = (200, {"data": [*paid, {"id": "outro/pago"}]})
        data = {"provider": "openrouter", "name": "casa", "url": "", "key": KEY, "model": ""}
        found = self.order("/api/accounts/connect", data)[1]
        self.assertFalse(found["done"])
        self.assertIn("caro/modelo", [item["id"] for item in found["models"]])
        self.assertEqual(accounts.load(self.paths), {})
        found = self.order("/api/accounts/connect", {**data, "model": "caro/modelo"})[1]
        self.assertTrue(found["done"])

    def test_escrever_pede_sessao_e_prova_como_o_resto(self):
        fields = ("provider", "name", "url", "key", "model")
        for path, data in (
            ("/api/accounts/login", {"provider": "openrouter", "name": ""}),
            ("/api/accounts/connect", dict.fromkeys(fields, "x")),
            ("/api/bots/connect", {"name": "a", "token": TOKEN}),
            ("/api/mesh/invite", {}),
            ("/api/mesh/answer", {"answer": "yes"}),
            ("/api/mesh/enter", {"code": "x"}),
        ):  # fmt: skip
            with self.subTest(path):
                self.assertEqual(self.order(path, data, session=False)[0], 401)
                self.assertEqual(self.order(path, data, headers={"X-Ryx-CSRF": "x"})[0], 403)
                self.assertEqual(
                    self.order(path, data, headers={"Origin": "https://x.com"})[0], 403
                )
                self.assertEqual(self.order(path, {**data, "extra": "1"})[0], 400)


class MeshJoinTest(LoginCase):
    """O convite pelo painel: o código só aparece para quem tem a sessão, e o sim é um pedido."""

    def tearDown(self):
        joined = self.server.service._joining
        if joined is not None:
            joined.close()

    def show(self, network=("127.0.0.1", False)):
        with (
            mock.patch.object(server_module, "network", return_value=network),
            mock.patch.object(mesh, "nearby", return_value=True),
            mock.patch.object(joining, "own_card", return_value=card("casa")),
        ):
            return self.order("/api/mesh/invite", {})

    def test_mostra_o_codigo_e_fecha_quando_a_pessoa_sai(self):
        status, body = self.show()
        self.assertEqual((status, body["state"]), (200, "WAITING"), body)
        self.assertRegex(body["code"], r"^([0-9A-Z]{4}-){5}[0-9A-Z]{4}$")
        _, _, now = self.ask("GET", "/api/mesh/join")
        self.assertEqual(json.loads(now)["code"], body["code"])
        self.assertEqual(self.ask("GET", "/api/mesh/join", session=False)[0], 401)
        self.assertEqual(self.order("/api/mesh/answer", {"answer": "yes"})[0], 409)
        self.assertEqual(self.order("/api/mesh/answer", {"answer": "close"})[1]["state"], "CLOSED")

    def test_sem_wifi_e_codigo_ruim_dizem_o_porque(self):
        status, body = self.show((None, False))
        self.assertEqual(status, 409)
        self.assertIn("Wi-Fi", body["error"])
        for code in ("", "x" * 500, make_code("8.8.8.8", 4000, b"12345678")):
            with self.subTest(code[:9]):
                self.assertEqual(self.order("/api/mesh/enter", {"code": code})[0], 409)
        self.assertEqual(json.loads(self.ask("GET", "/api/mesh/join")[2])["state"], "IDLE")


class FakeTelegram:
    def __init__(self, token):
        if token != TOKEN:
            raise TelegramError("token recusado", 401)

    def call(self, _method, **_params):
        return {"username": "meu_bot"}

    def send(self, *_args):
        pass


class BotLoginTest(LoginCase):
    def connect(self, name="ajuda", token=TOKEN, pair=None):
        with (
            mock.patch.object(personas.identify, "__defaults__", (FakeTelegram,)),
            mock.patch.object(bot, "pair", pair or (lambda _api, _code: 42)),
        ):
            found = self.order("/api/bots/connect", {"name": name, "token": token})
            until = time.monotonic() + 10
            while self.bots()["pairing"] and self.bots()["pairing"]["state"] == "WAITING":
                self.assertLess(time.monotonic(), until)
                time.sleep(0.02)
        return found

    def bots(self):
        _, _, body = self.ask("GET", "/api/bots")
        self.assertNotIn(TOKEN.encode(), body)
        return json.loads(body)

    def test_liga_um_bot_de_ia_e_o_de_controle(self):
        status, body = self.connect()
        self.assertEqual(status, 200, body)
        self.assertTrue(body["url"].startswith("https://t.me/meu_bot?start="))
        found = self.bots()
        self.assertEqual((found["pairing"]["state"], found["items"][0]["name"]), ("DONE", "ajuda"))
        self.assertFalse(found["items"][0]["enabled"])
        self.connect("controle")
        self.assertEqual(bot.load(self.paths)["owner"], 42)

    def test_token_errado_nome_ruim_e_pareamento_que_vence(self):
        self.assertEqual(self.connect("ajuda", "1:x")[0], 409)
        self.assertEqual(self.connect(name="../x")[0], 409)

        def late(_api, _code):
            raise TelegramError("ninguém abriu o endereço")

        self.connect(pair=late)
        self.assertEqual(self.bots()["pairing"]["state"], "FAILED")
        self.assertEqual(personas.load(self.paths), {})


if __name__ == "__main__":
    unittest.main()
