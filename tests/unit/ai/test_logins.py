"""Login direto com chave que vence (ADR-0020): troca, renovação e o que fazer quando ela falha."""

from __future__ import annotations

import threading
import time
import unittest
from dataclasses import replace
from unittest import mock

from ryx.ai import accounts, logins
from ryx.ai.accounts import DOORS, Account, Grant
from ryx.ai.providers import ProviderError
from ryx.core.outcome import UserError
from ryx.modules import accounts as cli
from ryx.modules import ai
from tests.unit.ai.test_accounts import AccountCase, said

ACCESS, RENEW = "acesso-" + "a" * 40, "renova-" + "b" * 40
BACK = "http://localhost:8765/entrar"
CLIENT = "https://uts.kiloapps.io/oauth/dcr/1f0c"


def token(key=ACCESS, renew=RENEW, lasts=600, **extra):
    return 200, {"access_token": key, "token_type": "Bearer", "expires_in": lasts,
                 "refresh_token": renew, **extra}  # fmt: skip


class LoginsCase(AccountCase):
    def setUp(self):
        super().setUp()
        url = self.server.url
        self.server.routes |= {
            "/register": (201, {"client_id": CLIENT}),
            "/token": token(),
        }
        for name, table in (
            ("DOORS", {
                **DOORS,
                "kilo": replace(DOORS["kilo"], token=f"{url}/token", register=f"{url}/register"),
                "pollinations": replace(DOORS["pollinations"], token=f"{url}/token"),
            }),
            ("PROVIDERS", {
                **accounts.PROVIDERS,
                "kilo": replace(accounts.PROVIDERS["kilo"], url=f"{url}/v1"),
                "pollinations": replace(accounts.PROVIDERS["pollinations"], url=f"{url}/v1"),
            }),
        ):  # fmt: skip
            for place in (accounts, logins) if name == "DOORS" else (accounts,):
                patch = mock.patch.object(place, name, table)
                patch.start()
                self.addCleanup(patch.stop)

    def paths_seen(self):
        return [path for path, _, _ in self.server.seen]

    def bodies(self, path):
        return [body for where, _, body in self.server.seen if where == path]

    def saved(self, **extra):
        given = {"renew": RENEW, "client": CLIENT, "until": 1, **extra}
        account = Account("casa", "kilo", f"{self.server.url}/v1", ACCESS, "bom/gratis:free",
                          **given)  # fmt: skip
        accounts.save(self.paths, account)
        return account


class EnterTest(LoginsCase):
    def test_kilo_registra_o_aparelho_troca_e_guarda(self):
        login = logins.open_login("kilo", BACK)
        asked = self.bodies("/register")[0]
        self.assertEqual(asked["redirect_uris"], [BACK])
        self.assertEqual(asked["token_endpoint_auth_method"], "none")
        found = cli.finish(self.ctx, login, "codigo-certo", "")
        body = self.bodies("/token")[0]
        self.assertEqual(body, {
            "grant_type": "authorization_code", "code": "codigo-certo", "client_id": CLIENT,
            "code_verifier": login.verifier, "redirect_uri": BACK,
        })  # fmt: skip
        self.assertEqual((found.key, found.renew, found.client), (ACCESS, RENEW, CLIENT))
        self.assertAlmostEqual(found.until, time.time() + 600, delta=5)
        self.assertEqual(accounts.get(self.paths, "kilo"), found)
        for secret in (ACCESS, RENEW):
            self.assertNotIn(secret, repr(found) + "".join(self.lines))

    def test_pede_so_o_minimo(self):
        kilo = logins.open_login("kilo", BACK).url
        self.assertIn("scope=kilo-gateway%3Ainference&", kilo + "&")
        flower = logins.open_login("pollinations", BACK, 3).url
        self.assertIn("models=text", flower)
        self.assertIn("budget=3", flower)
        self.assertNotIn("scope=", flower)
        self.assertNotIn("client_id", flower)

    def test_sem_modelo_gratis_vale_o_de_entrada_do_servico(self):
        first = accounts.PROVIDERS["pollinations"].first
        self.server.routes["/v1/models"] = (200, {"data": [
            {"id": "a/imagem", "output_modalities": ["image"]}, {"id": "b/caro"}, {"id": first},
        ]})  # fmt: skip
        login = logins.open_login("pollinations", BACK)
        self.assertEqual(cli.finish(self.ctx, login, "codigo-certo", "").model, first)

    def test_entrar_de_novo_mantem_modelo_e_tetos(self):
        self.saved(renew="", max_tokens=99, daily=7)
        login = logins.open_login("kilo", BACK)
        found = cli.finish(self.ctx, login, "codigo-certo", "casa")
        self.assertEqual((found.model, found.max_tokens, found.daily), ("bom/gratis:free", 99, 7))
        self.assertEqual(found.renew, RENEW)

    def test_servico_que_responde_errado_nao_vira_conta(self):
        bad = [(200, {}), (200, {"access_token": ACCESS, "token_type": "mac"}), (200, []),
               (200, {"access_token": "com espaço", "token_type": "Bearer"}), (400, {"error": "x"}),
               (503, {}), (302, {}), (200, b"lixo")]  # fmt: skip
        for reply in bad:
            with self.subTest(reply):
                self.server.routes["/token"] = reply
                login = logins.open_login("kilo", BACK)
                with self.assertRaises(UserError):
                    cli.finish(self.ctx, login, "codigo-certo", "")
        self.assertEqual(accounts.load(self.paths), {})
        for client in (None, 7, "", "com espaço", "x" * 300):
            with self.subTest(client):
                self.server.routes["/register"] = (201, {"client_id": client})
                with self.assertRaises(ProviderError):
                    logins.open_login("kilo", BACK)

    def test_sem_painel_so_quem_mostra_o_codigo(self):
        for name in ("kilo", "pollinations"):
            with self.subTest(name), self.assertRaisesRegex(UserError, "painel"):
                logins.open_login(name)


class RenewTest(LoginsCase):
    def key(self):
        return logins.current_key(self.paths, "casa")

    def test_chave_viva_nao_mexe_na_rede(self):
        self.saved(until=int(time.time()) + 300)
        self.assertEqual(self.key(), ACCESS)
        self.assertEqual(self.server.seen, [])

    def test_renova_guarda_as_duas_e_usa_a_nova(self):
        self.saved()
        self.server.routes["/token"] = token("nova-chave-1", "novo-renova-1")
        self.assertEqual(self.key(), "nova-chave-1")
        self.assertEqual(self.key(), "nova-chave-1")
        wanted = {"grant_type": "refresh_token", "refresh_token": RENEW, "client_id": CLIENT}
        self.assertEqual(self.bodies("/token"), [wanted])
        self.assertEqual(accounts.get(self.paths, "casa").renew, "novo-renova-1")

    def test_bot_aberto_ha_dias_pergunta_com_a_chave_nova(self):
        self.saved()
        self.server.routes["/token"] = token("nova-chave-1", "novo-renova-1")
        brain = ai.build(self.ctx, "conta:casa", {})
        self.assertEqual(brain.chat([{"role": "user", "content": "oi"}], 9).text, "oi")
        sent = [h["Authorization"] for p, h, _ in self.server.seen if p.endswith("completions")]
        self.assertEqual(sent, ["Bearer nova-chave-1"])

    def test_dez_ao_mesmo_tempo_renovam_uma_vez(self):
        self.saved()

        def slow(handler):
            time.sleep(0.2)
            raw = b'{"access_token":"nova-chave-1","token_type":"bearer","expires_in":600,'
            raw += b'"refresh_token":"novo-renova-1"}'
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(raw)))
            handler.end_headers()
            handler.wfile.write(raw)

        self.server.routes["/token"] = slow
        found = []
        crowd = [threading.Thread(target=lambda: found.append(self.key())) for _ in range(10)]
        for one in crowd:
            one.start()
        for one in crowd:
            one.join(20)
        self.assertEqual(found, ["nova-chave-1"] * 10)
        self.assertEqual(self.paths_seen(), ["/token"])

    def test_sem_internet_o_login_continua_guardado(self):
        self.saved()
        gone = replace(accounts.DOORS["kilo"], token="http://127.0.0.1:9/token")  # noqa: S106
        with (
            mock.patch.object(logins, "DOORS", {"kilo": gone}),
            self.assertRaises(ProviderError) as caught,
        ):
            self.key()
        self.assertEqual(caught.exception.code, "offline")
        self.assertEqual(accounts.get(self.paths, "casa").renew, RENEW)

    def test_pediu_para_esperar_o_login_continua_guardado(self):
        self.saved()
        self.server.routes["/token"] = (429, {"error": "temporarily_unavailable"})
        with self.assertRaises(ProviderError) as caught:
            self.key()
        self.assertEqual(caught.exception.code, "rate_limit")
        self.assertEqual(accounts.get(self.paths, "casa").renew, RENEW)

    def test_resposta_perdida_ou_recusa_nao_repete_nunca(self):
        for reply in ((400, {"error": "invalid_grant"}), (503, {}), (200, {}), (200, b"cortad")):
            with self.subTest(reply):
                self.server.seen.clear()
                self.saved()
                self.server.routes["/token"] = reply
                for _ in range(3):
                    with self.assertRaisesRegex(ProviderError, "entre de novo"):
                        self.key()
                self.assertEqual(self.paths_seen(), ["/token"])
                account = accounts.get(self.paths, "casa")
                self.assertTrue(accounts.expired(account, time.time()))

    def test_login_novo_no_meio_da_renovacao_vence(self):
        self.saved()
        accounts.save(self.paths, replace(self.saved(), renew="login-novo-1", key="chave-dele"))
        accounts.renewed(self.paths, "casa", RENEW, Grant("chave-velha", "renova-velha", 9))
        accounts.renewed(self.paths, "casa", RENEW, None)
        found = accounts.get(self.paths, "casa")
        self.assertEqual((found.key, found.renew), ("chave-dele", "login-novo-1"))

    def test_mudar_o_modelo_nao_desfaz_a_renovacao(self):
        self.saved()
        self.server.routes["/token"] = token("nova-chave-1", "novo-renova-1")
        code, _ = self.run_cli("use", name="casa", model="caro/modelo", max_tokens=0, daily=5)
        self.assertEqual(code, 0)
        found = accounts.get(self.paths, "casa")
        self.assertEqual((found.model, found.daily), ("caro/modelo", 5))
        self.assertEqual((found.key, found.renew), ("nova-chave-1", "novo-renova-1"))

    def test_conta_apagada_nao_volta(self):
        self.saved()
        accounts.remove(self.paths, "casa")
        with self.assertRaises(UserError):
            accounts.renewed(self.paths, "casa", RENEW, Grant("chave-nova-1"))
        self.assertEqual(accounts.load(self.paths), {})

    def test_chave_sem_renovacao_avisa_quando_vence(self):
        now = int(time.time())
        self.saved(renew="", until=now + 5)
        self.assertEqual(self.key(), ACCESS)  # vale até o último segundo
        self.saved(renew="", until=now - 5)
        with self.assertRaisesRegex(ProviderError, "entre de novo"):
            self.key()
        self.assertIn("o login venceu", self.run_cli("list")[1])
        self.assertEqual(self.server.seen, [])

    def test_arquivo_de_antes_continua_valendo(self):
        accounts.save(self.paths, self.account())
        path = accounts.secret_path(self.paths)
        text = path.read_text("utf-8")
        for gone in ('"renew": "",', '"client": "",'):
            text = text.replace(gone, "")
        path.write_text(text.replace('"until": 0', '"outro": 0'), "utf-8")
        self.assertEqual(accounts.get(self.paths, "casa").until, 0)
        self.server.routes["/v1/chat/completions"] = said("ok")
        brain = ai.build(self.ctx, "conta:casa", {})
        self.assertEqual(brain.chat([{"role": "user", "content": "oi"}], 9).text, "ok")


if __name__ == "__main__":
    unittest.main()
