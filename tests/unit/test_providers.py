"""Contrato dos adaptadores de IA (ADR-0009). Servidor falso; o real está em tests/integration."""

from __future__ import annotations

import argparse
import json
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from ryx import providers, taskqueue
from ryx.modules import UserError, ai
from ryx.providers import LlamaServer, ProviderError, Rules
from ryx.scheduler import Facts
from tests.helpers import make_ctx, write

KEY = "chave-que-nao-pode-vazar-123"
PROPS = {"model_alias": "/x/tiny.gguf", "default_generation_settings": {"n_ctx": 512}}
DONE = {"content": "ola", "stop_type": "eos", "tokens_evaluated": 3, "tokens_predicted": 2}
ACTION = json.dumps({"kind": "checksum", "path": "config.toml"})


class FakeServer:
    """Responde o que o teste mandar, por caminho: (status, corpo) ou uma função do handler."""

    def __init__(self) -> None:
        self.routes = {
            "/health": (200, {"status": "ok"}),
            "/props": (200, PROPS),
            "/completion": (200, DONE),
        }
        self.seen: list[tuple[str, dict, object]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                outer.seen.append((self.path, dict(self.headers), body))
                route = outer.routes[self.path]
                if callable(route):
                    route(self)
                    return
                status, data = route
                raw = data if isinstance(data, bytes) else json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = answer

            def log_message(self, *_args):
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        self.http.handle_error = lambda *_a: None
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        self.thread = threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(5)


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.addCleanup(self.server.close)
        self.llama = LlamaServer(self.server.url, 5, KEY)

    def fail_code(self, call):
        with self.assertRaises(ProviderError) as caught:
            call()
        self.assertNotIn(KEY, str(caught.exception))
        return caught.exception.code, caught.exception.retry


class ContratoTest(ServerCase):
    """O mesmo contrato vale para todo adaptador."""

    def adapters(self):
        self.server.routes["/completion"] = (200, {**DONE, "content": ACTION})
        return [(Rules(), "checksum config.toml"), (self.llama, "hash da config")]

    def test_todo_adaptador_da_config_existe_e_diz_o_que_faz(self):
        settings = {"llama_url": "", "timeout_seconds": 1}
        for name in ai.AI_ADAPTERS:
            provider = providers.build(name, settings, {})
            self.assertEqual(provider.name, name)
            self.assertTrue(provider.supports <= {providers.GENERATE, providers.PROPOSE})
        with self.assertRaises(ProviderError):
            providers.build("nuvem", settings, {})

    def test_estado_proposta_e_o_que_nao_e_suportado(self):
        for provider, request in self.adapters():
            with self.subTest(provider=provider.name):
                self.assertEqual(provider.probe().state, providers.HEALTHY)
                action = providers.parse_action(provider.propose(request).text)
                self.assertEqual((action.kind, action.path), ("checksum", "config.toml"))
                if providers.GENERATE not in provider.supports:
                    code = self.fail_code(lambda p=provider: p.generate("oi", 5))
                    self.assertEqual(code, ("unsupported", False))

    def test_pedido_invalido_nem_chega_ao_adaptador(self):
        big = "a" * (providers.MAX_PROMPT_BYTES + 1)
        for provider, _request in self.adapters():
            for text, code in (("  ", "invalid"), (big, "too_large"), ("\ud800", "invalid")):
                with self.subTest(provider=provider.name, code=code):
                    got = self.fail_code(lambda p=provider, t=text: p.propose(t))
                    self.assertEqual(got, (code, False))
        self.assertEqual(self.server.seen, [])

    def test_rules_so_entende_o_formato_fixo(self):
        for text in ("me ajude", "checksum", "apagar tudo"):
            self.assertEqual(self.fail_code(lambda t=text: Rules().propose(t))[0], "invalid")


class LlamaTest(ServerCase):
    def test_gera_e_conta(self):
        reply = self.llama.generate("oi", 7)
        self.assertEqual(
            (reply.text, reply.stop, reply.prompt_tokens, reply.output_tokens), ("ola", "end", 3, 2)
        )
        path, headers, body = self.server.seen[0]
        self.assertEqual(path, "/completion")
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(body, {"prompt": "oi", "n_predict": 7, "stream": False})

    def test_estado(self):
        status = self.llama.probe()
        self.assertEqual((status.model, status.context_tokens), ("tiny.gguf", 512))
        loading = (503, {"error": {"code": 503, "type": "unavailable_error"}})
        cases = [
            ("/health", loading, providers.DEGRADED),
            ("/props", (401, {"error": {}}), providers.AUTHENTICATION_REQUIRED),
            ("/props", (500, b"x"), providers.FAILED),
            ("/props", (200, b"<html>"), providers.FAILED),
            ("/props", (200, []), providers.FAILED),
        ]
        for path, answer, state in cases:
            with self.subTest(state=state, answer=answer):
                with mock.patch.dict(self.server.routes, {path: answer}):
                    self.assertEqual(self.llama.probe().state, state)
        self.assertEqual(LlamaServer("", 1).probe().state, providers.CONFIGURATION_REQUIRED)
        remote = LlamaServer("http://exemplo.com:80", 1)
        self.assertEqual(remote.probe().state, providers.CONFIGURATION_REQUIRED)

    def test_medida_que_o_servidor_nao_deu_fica_desconhecida(self):
        self.server.routes["/props"] = (200, {"default_generation_settings": {"n_ctx": True}})
        status = self.llama.probe()
        self.assertEqual((status.model, status.context_tokens), (None, None))
        self.server.routes["/completion"] = (200, {"content": "x", "tokens_predicted": -1})
        reply = self.llama.generate("oi", 1)
        self.assertEqual(
            (reply.stop, reply.prompt_tokens, reply.output_tokens), ("unknown", None, None)
        )

    def test_falhas_viram_codigo_estavel(self):
        context = {"error": {"type": "exceed_context_size_error", "message": "segredo do pedido"}}
        cases = [
            ((401, {}), ("auth", False)),
            ((403, {}), ("auth", False)),
            ((429, {}), ("rate_limit", True)),
            ((503, {}), ("loading", True)),
            ((400, context), ("too_large", False)),
            ((400, {"error": {"message": "segredo do pedido"}}), ("failed", False)),
            ((500, b"nao e json"), ("failed", True)),
            ((200, b"nao e json"), ("bad_response", False)),
            ((200, {"content": 3}), ("bad_response", False)),
            ((200, b"[" * 100_000), ("bad_response", False)),
        ]
        for answer, expected in cases:
            with self.subTest(answer=str(answer)[:50]):
                self.server.routes["/completion"] = answer
                self.assertEqual(self.fail_code(lambda: self.llama.generate("oi", 1)), expected)
                try:
                    self.llama.generate("oi", 1)
                except ProviderError as exc:
                    self.assertNotIn("segredo do pedido", str(exc))

    def test_redirecionamento_nao_e_seguido(self):
        other = FakeServer()
        self.addCleanup(other.close)

        def redirect(handler):
            handler.send_response(307)
            handler.send_header("Location", other.url + "/completion")
            handler.send_header("Content-Length", "0")
            handler.end_headers()

        self.server.routes["/completion"] = redirect
        self.assertEqual(self.fail_code(lambda: self.llama.generate("oi", 1))[0], "failed")
        self.assertEqual(other.seen, [])

    def test_proxy_do_ambiente_e_ignorado(self):
        proxy = {"HTTP_PROXY": "http://127.0.0.1:1", "http_proxy": "http://127.0.0.1:1"}
        with mock.patch.dict("os.environ", proxy):
            self.assertEqual(self.llama.generate("oi", 1).text, "ola")

    def test_endereco_de_fora_nunca_abre_conexao(self):
        with mock.patch("http.client.HTTPConnection") as connection:
            for url in ("http://exemplo.com:80", "http://10.0.0.2:80", "http://localhost:80"):
                code = self.fail_code(lambda u=url: LlamaServer(u, 1).generate("oi", 1))
                self.assertEqual(code[0], "invalid")
        connection.assert_not_called()

    def test_prazo_vale_para_a_resposta_inteira(self):
        def drip(handler):
            handler.send_response(200)
            handler.end_headers()
            for _ in range(40):  # cada pedaço chega a tempo; a soma, não
                handler.wfile.write(b" ")
                handler.wfile.flush()
                time.sleep(0.05)

        self.server.routes["/completion"] = drip
        started = time.monotonic()
        slow = LlamaServer(self.server.url, 0.3)
        self.assertEqual(self.fail_code(lambda: slow.generate("oi", 1)), ("timeout", True))
        self.assertLess(time.monotonic() - started, 3)

    def test_prazo_estourado_fecha_a_conexao(self):
        """É o fechamento que faz o llama-server parar de gerar."""
        closed = threading.Event()

        def endless(handler):
            handler.send_response(200)
            handler.end_headers()
            try:
                for _ in range(200):
                    handler.wfile.write(b" ")
                    time.sleep(0.02)
            except OSError:
                closed.set()

        self.server.routes["/completion"] = endless
        with self.assertRaises(ProviderError) as caught:
            LlamaServer(self.server.url, 0.2).generate("oi", 1)
        self.assertEqual(caught.exception.code, "timeout")
        self.assertTrue(closed.wait(3))

    def test_resposta_gigante_e_cortada(self):
        # JSON válido e completo: só o tamanho pode recusar.
        padding = b" " * providers.MAX_REPLY_BYTES
        self.server.routes["/completion"] = (200, json.dumps(DONE).encode() + padding)
        self.assertEqual(self.fail_code(lambda: self.llama.generate("oi", 1))[0], "bad_response")

    def test_servidor_desligado_ou_que_nao_fala_http(self):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{free.getsockname()[1]}"
        off = LlamaServer(url, 1)
        self.assertEqual(self.fail_code(lambda: off.generate("oi", 1)), ("unavailable", True))
        self.assertEqual(off.probe().state, providers.UNAVAILABLE)
        self.server.routes["/completion"] = lambda handler: handler.wfile.write(b"lixo\r\n\r\n")
        self.assertEqual(self.fail_code(lambda: self.llama.generate("oi", 1))[0], "unavailable")

    def test_proposta_cortada_no_meio_e_recusada(self):
        self.server.routes["/completion"] = (200, {**DONE, "content": "{", "stop_type": "limit"})
        self.assertEqual(self.fail_code(lambda: self.llama.propose("x"))[0], "bad_response")


class AcaoTest(unittest.TestCase):
    """A1: saída de modelo nunca vira comando."""

    def test_so_aceita_acao_da_lista(self):
        def action(**changes):
            return json.dumps({"kind": "checksum", "path": "a", **changes})

        bad = [
            "rm -rf ~",
            "[]",
            "[" * 1500,
            action(kind="shell"),
            action(kind=["checksum"]),
            action(extra=1),
            json.dumps({"kind": "checksum"}),
            action(path=3),
            action(path="--apply"),
            action(path="../../etc/passwd"),
            action(path="/etc/passwd"),
            action(path="a\x1b[2J"),
            action(path="a\nrm"),
            action(path="a" * 3000),
        ]
        for text in bad:
            with self.subTest(text=text[:40]), self.assertRaises(ProviderError) as caught:
                providers.parse_action(text)
            self.assertEqual(caught.exception.code, "bad_response")
        self.assertEqual(providers.parse_action(action()).path, "a")

    def test_o_modelo_conhece_todos_os_tipos(self):
        for kind in taskqueue.KINDS:
            self.assertIn(f"\n{kind}: ", providers._PROPOSE_PROMPT)

    def test_clean_tira_controle_do_terminal(self):
        self.assertEqual(providers.clean("a\x1b[31mb\r\x07\u202ec\n\td"), "a[31mbc\n\td")


class CliTest(ServerCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx, self.lines = make_ctx(Path(tmp.name))
        self.ctx.config.values["ai"].update(
            adapter="llama", llama_url=self.server.url, timeout_seconds=5
        )
        write(self.ctx.paths.config_dir / "config.toml", "")
        self.facts = Facts("personal", False, 4000, 9000, open_tasks=0)

    def cli(self, action, text="oi", env=None, **values):
        args = {"text": text, "adapter": None, "yes": False, "max_tokens": 5, **values}
        with mock.patch.object(ai.facts, "measure_facts", lambda *_a: self.facts):
            return ai.run(argparse.Namespace(action=action, **args), self.ctx, env or {})

    def test_status_e_ask(self):
        env = {providers.KEY_VAR: KEY}
        self.assertEqual(self.cli("status", env=env), 0)
        self.assertIn("llama: HEALTHY", "\n".join(self.lines))
        self.assertEqual(self.cli("ask", env=env), 0)
        self.assertIn("ola", self.lines)
        self.assertIn("3 tokens lidos, 2 gerados", self.lines[-1])
        self.assertNotIn(KEY, "\n".join(self.lines))

    def test_proposta_nao_enfileira_e_cita_o_caminho(self):
        name = "a; rm -rf x"
        write(self.ctx.paths.config_dir / name, "")
        action = json.dumps({"kind": "checksum", "path": name})
        self.server.routes["/completion"] = (200, {**DONE, "content": action})
        self.cli("propose")
        self.assertIn("ryx tasks submit checksum 'a; rm -rf x' --apply", self.lines[-1])
        self.assertEqual(taskqueue.open_queue(self.ctx.paths).list_tasks(), [])
        action = json.dumps({"kind": "checksum", "path": "nao-existe"})
        self.server.routes["/completion"] = (200, {**DONE, "content": action})
        with self.assertRaisesRegex(UserError, "não existe"):
            self.cli("propose")

    def test_falha_nao_troca_de_adaptador(self):
        self.server.routes["/completion"] = (429, {})
        with mock.patch.object(Rules, "propose", side_effect=AssertionError("trocou")):
            with self.assertRaisesRegex(UserError, "esperar; tente de novo"):
                self.cli("propose", "checksum config.toml")

    def test_rules_nao_responde_pergunta(self):
        with self.assertRaisesRegex(UserError, "não gera texto"):
            self.cli("ask", adapter="rules")

    def test_celular_pessoal_pede_yes_e_respeita_bateria(self):
        phone = Facts("personal", True, 2000, 9000, 80, False, 30.0, 0)
        self.facts = phone
        with self.assertRaisesRegex(UserError, "--yes"):
            self.cli("ask")
        self.facts = Facts("personal", None, None, 9000, open_tasks=0)
        with self.assertRaisesRegex(UserError, "--yes"):
            self.cli("ask")
        self.assertEqual(self.server.seen, [])
        self.facts = phone
        self.assertEqual(self.cli("ask", yes=True), 0)
        self.facts = Facts("personal", True, 2000, 9000, 20, False, 30.0, 0)
        with self.assertRaisesRegex(UserError, "bateria em 20%"):
            self.cli("ask", yes=True)
        self.cli("propose", "checksum config.toml", adapter="rules")  # sem modelo, sem trava

    def test_limite_de_tokens(self):
        for value in (0, providers.MAX_TOKENS + 1):
            with self.assertRaisesRegex(UserError, "limite de tokens"):
                self.cli("ask", max_tokens=value)


if __name__ == "__main__":
    unittest.main()
