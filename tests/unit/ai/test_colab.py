"""Modelo no Colab (ADR-0009): token fora do backup, só HTTPS, e a config do OpenCode preservada."""

from __future__ import annotations

import io
import json
import stat
import tempfile
import unittest
from argparse import ArgumentParser
from pathlib import Path
from unittest import mock

from ryx.ai import colab, dialogue, providers
from ryx.ai.adapters.colab import Colab
from ryx.core.outcome import UserError
from ryx.dashboard.service.readings import read_ai
from ryx.host import backup
from ryx.modules import ai
from ryx.work.scheduler import Facts
from tests.helpers import IS_WINDOWS, make_ctx, write
from tests.unit.ai.test_providers import FakeServer

TOKEN = "token-que-nao-pode-vazar-123"  # noqa: S105
URL = "https://exemplo.trycloudflare.com"
SAID = {
    "choices": [
        {"finish_reason": "stop", "message": {"content": "ola", "reasoning_content": "pensei"}}
    ],
    "usage": {"prompt_tokens": 7, "completion_tokens": 2},
}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx, self.lines = make_ctx(Path(tmp.name))
        self.paths = self.ctx.paths
        self.server = FakeServer()
        self.addCleanup(self.server.close)
        self.server.routes["/v1/models"] = (200, {"data": [{"id": "modelo-x"}]})
        self.server.routes["/v1/chat/completions"] = (200, SAID)

    def cli(self, *argv, env=None, typed=""):
        parser = ArgumentParser()
        ai.add_parser(parser.add_subparsers())
        args = parser.parse_args(["ai", *argv])
        facts = Facts("personal", True, 2000, 9000, 80, False, 30.0, 0)
        with (
            mock.patch.object(dialogue.facts, "measure_facts", lambda *_a: facts),
            mock.patch.object(ai.sys, "stdin", io.StringIO(typed)),
        ):
            return ai.run(args, self.ctx, env or {})

    def set_up(self, *extra):
        argv = ("colab-set", "--url", self.server.url, "--token-env", "T", *extra)
        return self.cli(*argv, "--apply", env={"T": TOKEN})

    @property
    def text(self):
        return "\n".join(self.lines)

    def refuse(self, message, *argv, **options):
        with self.assertRaisesRegex(UserError, message) as caught:
            self.cli(*argv, **options)
        self.assertNotIn(TOKEN, str(caught.exception))


class EnderecoTest(unittest.TestCase):
    def test_aceita_https_e_o_proprio_aparelho(self):
        for raw in (URL, f"{URL}/", f"{URL}/v1", f" {URL}/v1/ "):
            self.assertEqual(colab.normalize_url(raw), URL)
        self.assertEqual(colab.normalize_url(f"{URL}:8443/v1"), f"{URL}:8443")
        self.assertEqual(colab.normalize_url("http://127.0.0.1:8080/v1"), "http://127.0.0.1:8080")

    def test_recusa_o_resto(self):
        bad = ("", "http://exemplo.com", "https://a b.com", "file:///etc/passwd", f"{URL}/outra")
        more = (
            "https://u:s@exemplo.com",
            f"{URL}?x=1",
            f"{URL}:99999",
            f"{URL}\n",
            "https://-a.com",
        )
        for raw in (*bad, *more[:-2], more[-1], "https://exemplo.com\r\nX: y"):
            with self.subTest(raw=raw), self.assertRaises(UserError):
                colab.normalize_url(raw)


class GuardarTest(Base):
    def test_simulacao_nao_grava_nem_conversa(self):
        self.assertEqual(self.cli("colab-set", "--url", self.server.url), 0)
        self.assertEqual(self.server.seen, [])
        self.assertFalse(colab.secret_path(self.paths).exists())

    def test_guarda_descobre_o_modelo_e_nao_mostra_o_token(self):
        self.assertEqual(self.set_up(), 0)
        saved = colab.load(self.paths)
        self.assertEqual((saved.token, saved.model), (TOKEN, "modelo-x"))
        self.assertNotIn(TOKEN, self.text + repr(saved))
        if not IS_WINDOWS:
            mode = stat.S_IMODE(colab.secret_path(self.paths).stat().st_mode)
            self.assertEqual(mode, 0o600)

    def test_token_nao_entra_no_backup(self):
        write(self.paths.config_dir / "config.toml", "")
        self.set_up()
        made = backup.create_backup(self.paths, [self.paths.config_dir])
        restored = self.paths.home / "volta"
        files = backup.restore_backup(made.archive, restored)
        self.assertTrue(files)
        self.assertFalse(any(TOKEN in item.read_text("utf-8") for item in files if item.is_file()))

    def test_sem_terminal_exige_a_variavel_e_o_token_nunca_e_argumento(self):
        self.refuse("--token-env", "colab-set", "--url", self.server.url, "--apply")
        self.refuse("vazia", "colab-set", "--url", URL, "--token-env", "NADA", "--apply")
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            self.cli("colab-set", "--url", URL, "--token", TOKEN)
        self.refuse("NOME", "colab-set", "--url", URL, "--token-env", TOKEN, "--apply")

    def test_servidor_que_nao_diz_o_modelo(self):
        self.server.routes["/v1/models"] = (200, {"data": []})
        argv = ("colab-set", "--url", self.server.url, "--token-env", "T", "--apply")
        self.refuse("--model", *argv, env={"T": TOKEN})
        self.assertFalse(colab.secret_path(self.paths).exists())

    def test_arquivo_da_versao_antiga_vale_e_sai_ao_guardar_de_novo(self):
        old = {"url": f"{URL}/v1", "token": TOKEN, "model": "antigo", "ctx": 8192, "max_tokens": 9}
        write(colab.legacy_path(self.paths), json.dumps(old))
        self.assertEqual(colab.load(self.paths), colab.Settings(URL, TOKEN, "antigo", 8192, 9))
        self.set_up()
        self.assertFalse(colab.legacy_path(self.paths).exists())
        self.assertEqual(colab.load(self.paths).model, "modelo-x")

    def test_arquivo_estragado_nao_vaza_nem_derruba_os_outros(self):
        for text in ("{", "[]", json.dumps({"url": "http://x.com", "token": TOKEN, "model": "m"})):
            write(colab.secret_path(self.paths), text)
            with self.assertRaisesRegex(UserError, "inválido") as caught:
                colab.load(self.paths)
            self.assertNotIn(TOKEN, str(caught.exception))
        self.assertEqual(self.cli("status"), 0)
        self.assertIn("colab: CONFIGURATION_REQUIRED", self.text)
        self.assertIn("rules: HEALTHY", self.text)
        shown = {item["name"]: item for item in read_ai(self.ctx, {})["adapters"]}
        self.assertEqual(shown["colab"]["state"], providers.CONFIGURATION_REQUIRED)

    def test_remover(self):
        self.set_up()
        self.cli("colab-remove", "--apply")  # sem --yes só simula
        self.assertTrue(colab.secret_path(self.paths).exists())
        self.cli("colab-remove", "--apply", "--yes")
        self.assertIsNone(colab.load(self.paths))


class PerguntaTest(Base):
    def test_so_sai_do_aparelho_com_share(self):
        self.set_up()
        self.server.seen.clear()
        self.refuse("--share", "ask", "oi", "--adapter", "colab")
        self.refuse("--share", "chat", "--adapter", "colab")
        self.assertEqual(self.server.seen, [])

    def test_pergunta_manda_o_token_so_no_cabecalho(self):
        self.set_up("--max-tokens", "2000")
        self.lines.clear()
        self.assertEqual(self.cli("ask", "oi", "--adapter", "colab", "--share"), 0)
        path, headers, body = self.server.seen[-1]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")
        self.assertEqual((body["model"], body["max_tokens"]), ("modelo-x", 2000))
        self.assertEqual(self.lines[0], "ola")
        self.assertIn("7 tokens lidos, 2 gerados", self.lines[-1])
        self.assertNotIn("pensei", self.text)
        self.cli("ask", "oi", "--adapter", "colab", "--share", "--show-think")
        self.assertIn("pensei", self.text)

    def test_falhas_sao_explicadas_sem_o_token(self):
        self.set_up()
        empty = {"choices": [{"finish_reason": "length", "message": {"content": ""}}]}
        cases = (
            ((401, {}), "recusou o token"),
            ((530, b"<html>"), "sessão do Colab pode ter acabado"),
            ((200, {"choices": []}), "formato inesperado"),
            ((200, empty), "aumente --max-tokens"),
        )
        for route, message in cases:
            with self.subTest(message=message):
                self.server.routes["/v1/chat/completions"] = route
                self.refuse(message, "ask", "oi", "--adapter", "colab", "--share")
        self.refuse("limite", "ask", "oi", "--adapter", "colab", "--share", "--max-tokens", "0")

    def test_nao_configurado_nem_abre_conexao(self):
        self.refuse("colab-set", "ask", "oi", "--adapter", "colab", "--share")
        self.assertEqual(self.server.seen, [])

    def test_https_confere_o_certificado(self):
        saved = colab.Settings(URL, TOKEN, "m")
        connection = Colab(saved, 5)._connection(5)
        self.assertEqual((connection.host, connection.port), ("exemplo.trycloudflare.com", 443))
        self.assertTrue(connection._context.check_hostname)


class ConversaTest(Base):
    def chat(self, typed, *extra):
        return self.cli("chat", "--adapter", "colab", "--share", *extra, typed=typed)

    def sent(self):
        return [m["content"] for m in self.server.seen[-1][2]["messages"] if m["role"] != "system"]

    def test_leva_o_historico_e_clear_limpa(self):
        self.set_up()
        self.assertEqual(self.chat("um\n\ndois\n"), 0)
        self.assertEqual(self.sent(), ["um", "ola", "dois"])
        self.chat("um\n/clear\n/think\ntres\n/exit\nnunca\n")
        self.assertEqual(self.sent(), ["tres"])
        self.assertIn("pensei", self.text)

    def test_pergunta_que_falhou_nao_fica_no_historico(self):
        self.set_up()
        calls = []

        def once(handler):
            calls.append(1)
            status, data = (500, {}) if len(calls) == 1 else (200, SAID)
            raw = json.dumps(data).encode()
            handler.send_response(status)
            handler.send_header("Content-Length", str(len(raw)))
            handler.end_headers()
            handler.wfile.write(raw)

        self.server.routes["/v1/chat/completions"] = once
        self.assertEqual(self.chat("um\ndois\n"), 0)
        self.assertIn("erro: ", self.text)
        self.assertEqual(self.sent(), ["dois"])

    def test_conversa_longa_perde_o_comeco(self):
        self.set_up()
        with mock.patch.object(dialogue, "MAX_CHAT_BYTES", 10):
            self.chat("primeira\nsegunda\n")
        self.assertEqual(self.sent(), ["segunda"])
        self.assertIn("o começo saiu", self.text)

    def test_outro_adaptador_nao_conversa(self):
        self.refuse("não tem conversa", "chat")


class OpenCodeTest(Base):
    def config(self):
        return json.loads(colab.opencode_path(self.paths).read_text(encoding="utf-8"))

    def test_preserva_o_que_a_pessoa_configurou(self):
        mine = {
            "plugin": ["meu-plugin"],
            "permission": {"bash": {"*": "ask", "git *": "allow"}, "edit": "deny"},
            "agent": {"fast": {"prompt": "meu"}, "outro": {}},
            "instructions": ["minhas.md"],
            "provider": {"local": {}, "colab": {"models": {"velho": {}}}},
        }
        path = write(colab.opencode_path(self.paths), json.dumps(mine))
        self.set_up()  # já usava o Colab: atualiza junto
        got = self.config()
        self.assertEqual((got["plugin"], got["permission"]), (mine["plugin"], mine["permission"]))
        self.assertEqual(list(got["permission"]["bash"]), ["*", "git *"])
        self.assertEqual(got["agent"]["fast"], {"prompt": "meu"})
        self.assertIn("pro", got["agent"])
        self.assertEqual(got["instructions"][0], "minhas.md")
        self.assertEqual(set(got["provider"]), {"local", "colab"})
        self.assertEqual(set(got["provider"]["colab"]["models"]), {"velho", "modelo-x"})
        self.assertEqual(got["model"], "colab/modelo-x")
        first = path.with_name("opencode.json.antes-ryx")
        self.assertEqual(json.loads(first.read_text(encoding="utf-8")), mine)
        self.cli("opencode-sync", "--apply")
        self.assertEqual(json.loads(first.read_text(encoding="utf-8")), mine)
        self.assertEqual(self.config(), got)
        self.assertNotIn(TOKEN, self.text)

    def test_config_que_nao_da_para_ler_fica_intacta(self):
        path = write(colab.opencode_path(self.paths), '{ // comentário\n "plugin": [] }')
        before = path.read_bytes()
        argv = ("colab-set", "--url", self.server.url, "--token-env", "T", "--apply")
        self.refuse("não mexi", *argv, env={"T": TOKEN})
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(colab.secret_path(self.paths).exists())

    def test_quem_nao_usa_opencode_nao_ganha_config(self):
        self.set_up()
        self.assertFalse(colab.opencode_path(self.paths).exists())
        self.cli("opencode-sync")
        self.assertFalse(colab.opencode_path(self.paths).exists())
        self.cli("opencode-sync", "--apply")
        self.assertEqual(self.config()["provider"]["colab"]["options"]["apiKey"], TOKEN)


if __name__ == "__main__":
    unittest.main()
