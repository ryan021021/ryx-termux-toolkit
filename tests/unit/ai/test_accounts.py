"""Contas de IA (ADR-0020): login com PKCE, chave, teto, modelos e o que nunca pode vazar."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from ryx.ai import accounts, brains, dialogue, providers, signin
from ryx.ai.adapters.compat import Compat
from ryx.ai.providers import ProviderError
from ryx.core.outcome import UserError
from ryx.modules import accounts as cli
from tests.helpers import IS_WINDOWS, make_ctx, write
from tests.unit.ai.test_providers import FakeServer

KEY = "sk-or-v1-" + "a" * 40
MODELS = {
    "data": [
        {"id": "caro/modelo", "pricing": {"prompt": "0.001", "completion": "0.002"}},
        {"id": "bom/gratis:free", "pricing": {"prompt": "0", "completion": "0"},
         "context_length": 32000},
        {"id": "nome ruim\n", "pricing": {"prompt": "0", "completion": "0"}},
        "lixo",
    ]
}  # fmt: skip


def said(text, **extra):
    choice = {"message": {"content": text}, "finish_reason": extra.pop("stop", "stop")}
    return 200, {
        "choices": [choice],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
        **extra,
    }


class AccountCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.ctx, self.lines = make_ctx(Path(tmp.name))
        write(self.ctx.paths.config_dir / "config.toml", "")
        self.paths = self.ctx.paths
        self.server = FakeServer()
        self.addCleanup(self.server.close)
        self.server.routes = {
            "/v1/models": (200, MODELS),
            "/v1/chat/completions": said("oi"),
            "/v1/auth/keys": (200, {"key": KEY}),
        }

    def account(self, name="casa", **extra):
        given = {"model": "bom/gratis:free", "key": KEY, **extra}
        return accounts.Account(name, "outro", f"{self.server.url}/v1", **given)

    def run_cli(self, action, apply=True, yes=True, **given):
        self.lines.clear()
        defaults = {"name": "", "url": "", "key_env": None, "model": "", "max_tokens": 1024,
                    "daily": 100, "limit": 1, "find": "", "free": False}  # fmt: skip
        args = argparse.Namespace(action=action, apply=apply, yes=yes, **{**defaults, **given})
        return cli.run(args, self.ctx), "\n".join(self.lines)


class StoreTest(AccountCase):
    def test_guarda_le_e_apaga_sem_mostrar_a_chave(self):
        accounts.save(self.paths, self.account())
        found = accounts.get(self.paths, "conta:casa")
        self.assertEqual(found.key, KEY)
        self.assertNotIn(KEY, repr(found))
        if not IS_WINDOWS:
            mode = accounts.secret_path(self.paths).stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)
        self.assertTrue(accounts.remove(self.paths, "casa"))
        self.assertEqual(accounts.load(self.paths), {})

    def test_arquivo_estragado_e_recusado_sem_citar_o_conteudo(self):
        inside = json.dumps({"version": 1, "accounts": [{"key": KEY}]})
        for text in ("{", "[]", inside, "\xff" * 9):
            write(accounts.secret_path(self.paths), text)
            with self.subTest(text[:12]), self.assertRaises(UserError) as caught:
                accounts.load(self.paths)
            self.assertNotIn(KEY, str(caught.exception))

    def test_so_aceita_https_ou_este_aparelho(self):
        for url in ("http://192.168.0.5:11434/v1", "ftp://x/v1", "https://a:b@x.com/v1",
                    "https://x.com/v1?key=1", "javascript:alert(1)", "http://127.0.0.1.evil.com/v1",
                    "https://", "http://localhost.evil.com/v1"):  # fmt: skip
            with self.subTest(url), self.assertRaises(UserError):
                accounts.normalize_url(url)
        self.assertTrue(self.account().local)
        self.assertFalse(accounts.draft("groq", key=KEY).local)

    def test_teto_do_dia_barra_antes_de_mandar_e_vira_a_noite(self):
        account = self.account(daily=2)
        client = Compat(account, 5, lambda: accounts.spend(self.paths, account))
        for _ in range(2):
            client.generate("oi", 10)
        with self.assertRaisesRegex(UserError, "teto de 2"):
            client.generate("oi", 10)
        self.assertEqual(sum(path.endswith("completions") for path, *_ in self.server.seen), 2)
        path = accounts._count_path(self.paths)
        data = json.loads(path.read_text(encoding="utf-8"))
        write(path, json.dumps({**data, "day": "2020-01-01"}))
        client.generate("oi", 10)

    def test_conta_de_uso_ilegivel_nao_libera_gasto(self):
        write(accounts._count_path(self.paths), "x")
        with self.assertRaisesRegex(UserError, "ilegível"):
            accounts.spend(self.paths, self.account())


class LoginTest(AccountCase):
    def test_o_endereco_leva_so_o_resumo_e_a_troca_leva_o_segredo(self):
        login = accounts.start_login("openrouter", "http://localhost:9/entrar", 3)
        query = {k: v[0] for k, v in parse_qs(urlsplit(login.url).query).items()}
        digest = hashlib.sha256(login.verifier.encode()).digest()
        wanted = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        self.assertEqual(query["code_challenge"], wanted)
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertEqual((query["state"], query["limit"]), (login.state, "3"))
        self.assertNotIn(login.verifier, login.url)
        self.assertNotIn(login.verifier, repr(login))
        self.assertEqual(
            accounts.exchange_body(login, " abc123def456 ")["code_verifier"], login.verifier
        )
        self.assertNotEqual(login.state, accounts.start_login("openrouter").state)

    def test_quem_nao_tem_login_oficial_nao_ganha_um(self):
        for name in ("groq", "openai", "gemini", "anthropic", "nada"):
            with self.subTest(name), self.assertRaises(UserError):
                accounts.start_login(name)

    def test_troca_o_codigo_escolhe_um_gratis_e_guarda(self):
        with mock.patch.object(accounts, "PROVIDERS", self._here()):
            login = accounts.start_login("openrouter")
            found = signin.finish(self.ctx, login, "codigo-certo", "")
        self.assertEqual(
            (found.name, found.model, found.key), ("openrouter", "bom/gratis:free", KEY)
        )
        path, _, body = self.server.seen[0]
        self.assertEqual(path, "/v1/auth/keys")
        self.assertEqual(body["code"], "codigo-certo")

    def test_codigo_recusado_nao_grava_nada(self):
        self.server.routes["/v1/auth/keys"] = (403, {"error": {"message": "vencido"}})
        with mock.patch.object(accounts, "PROVIDERS", self._here()):
            login = accounts.start_login("openrouter")
            with self.assertRaisesRegex(UserError, "venceu ou já foi usado"):
                signin.finish(self.ctx, login, "codigo-vencido", "")
            with self.assertRaises(UserError):
                signin.finish(self.ctx, login, "tem espaço no meio", "")
        self.assertEqual(accounts.load(self.paths), {})

    def _here(self):
        from dataclasses import replace

        item = replace(accounts.PROVIDERS["openrouter"], url=f"{self.server.url}/v1")
        return {**accounts.PROVIDERS, "openrouter": item}


class ClientTest(AccountCase):
    def client(self, **extra):
        return Compat(self.account(**extra), 5)

    def test_lista_os_gratis_primeiro_e_descarta_nome_perigoso(self):
        found = self.client().models()
        self.assertEqual([item["id"] for item in found], ["bom/gratis:free", "caro/modelo"])
        self.assertEqual(found[0]["context"], 32000)

    def test_conversa_leva_a_chave_no_cabecalho_e_mais_nada(self):
        reply = self.client().chat([{"role": "user", "content": "oi"}], 50, "seja breve")
        self.assertEqual((reply.text, reply.stop, reply.output_tokens), ("oi", "end", 2))
        _, headers, body = self.server.seen[-1]
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(body["messages"][0], {"role": "system", "content": "seja breve"})
        self.assertNotIn(KEY, json.dumps(body))

    def test_cada_falha_do_servico_vira_um_erro_claro_sem_a_chave(self):
        cases = {401: "auth", 402: "budget", 404: "failed", 429: "rate_limit", 500: "failed"}
        for status, code in cases.items():
            self.server.routes["/v1/chat/completions"] = (
                status, {"error": {"message": f"chave {KEY} ruim"}})  # fmt: skip
            with self.subTest(status), self.assertRaises(ProviderError) as caught:
                self.client().generate("oi", 10)
            self.assertEqual(caught.exception.code, code)
            self.assertNotIn(KEY, str(caught.exception))

    def test_resposta_estranha_nao_vira_texto(self):
        for data in ({}, [], {"choices": []}, {"choices": [{"message": {"content": None}}]},
                     b"<html>", {"choices": "x"}, {"choices": [{"message": "x"}]}):  # fmt: skip
            self.server.routes["/v1/chat/completions"] = (200, data)
            with self.subTest(str(data)[:30]), self.assertRaises(ProviderError):
                self.client().generate("oi", 10)

    def test_controle_de_terminal_sai_da_resposta(self):
        self.server.routes["/v1/chat/completions"] = said("a\x1b[2Jb\nc")
        text = self.client().generate("oi", 10).text
        self.assertNotIn("\x1b", text)
        self.assertIn("\n", text)


class CommandTest(AccountCase):
    def test_ligar_simula_e_depois_grava_com_a_chave_da_variavel(self):
        url = f"{self.server.url}/v1"
        _, out = self.run_cli("connect", apply=False, provider="outro", url=url, name="casa")
        self.assertIn("[simulação]", out)
        self.assertEqual(self.server.seen, [])
        with mock.patch.dict(os.environ, {"MINHA": KEY}):
            code, out = self.run_cli("connect", provider="outro", url=url, name="casa",
                                     key_env="MINHA")  # fmt: skip
        self.assertEqual(code, 0)
        self.assertNotIn(KEY, out)
        self.assertEqual(accounts.get(self.paths, "casa").key, KEY)

    def test_chave_no_lugar_do_nome_da_variavel_nao_e_repetida(self):
        with self.assertRaises(UserError) as caught:
            self.run_cli("connect", provider="groq", key_env=KEY)
        self.assertNotIn(KEY, str(caught.exception))

    def test_conta_que_nao_responde_nao_e_gravada(self):
        self.server.routes["/v1/models"] = (401, {})
        url = f"{self.server.url}/v1"
        with self.assertRaisesRegex(UserError, "não consegui ligar"):
            self.run_cli("connect", provider="outro", url=url, name="casa")
        self.assertEqual(accounts.load(self.paths), {})

    def test_trocar_modelo_listar_e_sair(self):
        accounts.save(self.paths, self.account())
        self.run_cli("use", name="casa", model="caro/modelo", max_tokens=0, daily=7)
        found = accounts.get(self.paths, "casa")
        self.assertEqual((found.model, found.daily), ("caro/modelo", 7))
        with self.assertRaisesRegex(UserError, "não oferece"):
            self.run_cli("use", name="casa", model="nao/existe", max_tokens=0, daily=0)
        _, out = self.run_cli("models", name="casa", free=True)
        self.assertIn("bom/gratis:free grátis", out)
        self.assertNotIn("caro", out)
        self.assertIn("[simulação]", self.run_cli("remove", name="casa", yes=False)[1])
        self.run_cli("remove", name="casa")
        self.assertEqual(accounts.load(self.paths), {})

    def test_estado_do_programa_vem_so_do_codigo_de_saida(self):
        def ask(code):
            return lambda _argv: (code, "conta de fulano@exemplo.com")

        for code, wanted in ((0, providers.AUTHENTICATED), (1, providers.AUTHENTICATION_REQUIRED)):
            found = signin.program_state("claude", lambda _c: "/bin/claude", ask(code))
            self.assertEqual(found, wanted)
        self.assertEqual(signin.program_state("claude", lambda _c: None), providers.UNAVAILABLE)
        found = signin.program_state("grok", lambda _c: "/bin/grok")
        self.assertEqual(found, "NOT_VERIFIED")


class BrainTest(AccountCase):
    def test_nome_da_conta_vale_como_ia_e_o_resto_nao(self):
        for name in ("mesh", "llama", "conta:casa", "conta:a-b_1"):
            self.assertTrue(brains.valid(name), name)
        for name in (
            "rules",
            "conta:",
            "conta:A",
            "conta:../x",
            "conta:a b",
            "--apply",
            "",
            None,
            3,
        ):
            self.assertFalse(brains.valid(name), name)

    def test_conta_deste_aparelho_fica_e_a_de_fora_pede_liberacao(self):
        accounts.save(self.paths, self.account())
        away = accounts.draft("groq", key=KEY)
        accounts.save(self.paths, away)
        self.assertTrue(brains.stays(self.paths, "conta:casa"))
        self.assertFalse(brains.stays(self.paths, "conta:groq"))
        self.assertFalse(brains.stays(self.paths, "conta:sumiu"))
        history = [{"role": "user", "content": "oi"}]
        with self.assertRaisesRegex(UserError, "para fora do aparelho"):
            dialogue.converse(self.ctx, "conta:groq", history, {}, False, True)
        reply = dialogue.converse(self.ctx, "conta:casa", history, {}, False, True)
        self.assertEqual(reply.text, "oi")

    def test_reserva_so_entra_se_a_primeira_falhar_e_diz_quem_foi(self):
        accounts.save(self.paths, self.account())
        history = [{"role": "user", "content": "oi"}]
        found, by = dialogue.first_answer(
            self.ctx, ["conta:sumiu", "conta:casa"], history, {}, False, True
        )
        self.assertEqual((found.text, by), ("oi", "conta:casa"))
        with self.assertRaisesRegex(UserError, "sumiu"):
            dialogue.first_answer(self.ctx, ["conta:sumiu"], history, {}, False, True)


if __name__ == "__main__":
    unittest.main()
