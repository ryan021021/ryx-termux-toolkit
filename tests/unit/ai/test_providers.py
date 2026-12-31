"""Contrato dos adaptadores de IA (ADR-0009). Servidor falso; o real está em tests/integration."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qsl

from ryx.ai import adapters, dialogue, providers
from ryx.ai.adapters.claude import ClaudeCode
from ryx.ai.adapters.llama import _PROPOSE_PROMPT, LlamaServer
from ryx.ai.adapters.rules import Rules
from ryx.ai.providers import ProviderError
from ryx.core.outcome import UserError
from ryx.modules import ai
from ryx.network import mesh_tasks
from ryx.work.kinds import KINDS
from ryx.work.scheduler import Facts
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
                sent = self.rfile.read(size)
                form = "form-urlencoded" in (self.headers.get("Content-Type") or "")
                body = (
                    dict(parse_qsl(sent.decode())) if form else json.loads(sent) if size else None
                )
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


# Formato visto numa resposta real do Claude Code 2.1.358 em 25/12/2026.
SPOKEN = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "api_error_status": None,
    "stop_reason": "end_turn",
    "result": "ola",
    "total_cost_usd": 0.0103,
    "usage": {
        "input_tokens": 3,
        "cache_creation_input_tokens": 1000,
        "cache_read_input_tokens": 200,
        "output_tokens": 6,
    },
}
LOGGED = {"loggedIn": True, "authMethod": "oauth_token", "email": "pessoa@exemplo.com"}


class FakeClaude:
    """Um `claude` falso no PATH: anota como foi chamado e responde o que o teste mandar."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        script = (
            f"#!{sys.executable}\n"
            "import json, os, sys, time\n"
            f"box = {str(folder)!r}\n"
            "sent = sys.stdin.read()\n"
            "call = {'args': sys.argv[1:], 'stdin': sent, 'files': os.listdir('.'),\n"
            "        'env': sorted(os.environ)}\n"
            "open(box + '/calls', 'a').write(json.dumps(call) + '\\n')\n"
            "plan = json.load(open(box + '/' + ('auth' if sys.argv[1] == 'auth' else 'ask')))\n"
            "time.sleep(plan['sleep'])\n"
            "sys.stdout.write(plan['out'])\n"
            "sys.exit(plan['code'])\n"
        )
        (folder / "claude").write_text(script, encoding="utf-8")
        (folder / "claude").chmod(0o700)
        self.plan("auth", LOGGED)
        self.plan("ask", SPOKEN)

    def plan(self, name, out, code=0, sleep=0):
        text = out if isinstance(out, str) else json.dumps(out)
        body = json.dumps({"out": text, "code": code, "sleep": sleep})
        (self.folder / name).write_text(body, encoding="utf-8")

    @property
    def calls(self):
        path = self.folder / "calls"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return [json.loads(line) for line in lines]

    @property
    def env(self):
        return {"PATH": str(self.folder), providers.KEY_VAR: KEY}


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.addCleanup(self.server.close)
        self.llama = LlamaServer(self.server.url, 5, KEY)
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.fake = FakeClaude(Path(box.name))
        self.claude = ClaudeCode(0.05, 20, self.fake.env)

    def fail_code(self, call):
        with self.assertRaises(ProviderError) as caught:
            call()
        self.assertNotIn(KEY, str(caught.exception))
        return caught.exception.code, caught.exception.retry


class ContratoTest(ServerCase):
    """O mesmo contrato vale para todo adaptador."""

    def adapters(self):
        self.server.routes["/completion"] = (200, {**DONE, "content": ACTION})
        self.fake.plan("ask", {**SPOKEN, "structured_output": json.loads(ACTION)})
        return [
            (Rules(), "checksum config.toml"),
            (self.llama, "hash da config"),
            (self.claude, "hash da config"),
        ]

    def test_todo_adaptador_da_config_existe_e_diz_o_que_faz(self):
        settings = {"llama_url": "", "timeout_seconds": 1, "claude_max_usd": 0.0}
        for name in ai.AI_ADAPTERS:
            provider = adapters.build(name, settings, {})
            self.assertEqual(provider.name, name)
            known = {providers.GENERATE, providers.PROPOSE, providers.CHAT}
            self.assertTrue(provider.supports <= known)
        with self.assertRaises(ProviderError):
            adapters.build("nuvem", settings, {})

    def test_estado_proposta_e_o_que_nao_e_suportado(self):
        for provider, request in self.adapters():
            with self.subTest(provider=provider.name):
                ready = providers.AUTHENTICATED if provider.external else providers.HEALTHY
                self.assertEqual(provider.probe().state, ready)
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
        self.assertEqual((self.server.seen, self.fake.calls), ([], []))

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

    def test_prazo_vale_para_o_cabecalho(self):
        def drip(handler):
            handler.wfile.write(b"HTTP/1.1 200 OK\r\nX-Lento: ")
            for _ in range(60):  # cada byte chega a tempo; o cabeçalho inteiro, não
                handler.wfile.write(b"a")
                handler.wfile.flush()
                time.sleep(0.05)

        self.server.routes["/completion"] = drip
        started = time.monotonic()
        slow = LlamaServer(self.server.url, 0.3)
        self.assertEqual(self.fail_code(lambda: slow.generate("oi", 1)), ("timeout", True))
        self.assertLess(time.monotonic() - started, 1.5)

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


class ClaudeTest(ServerCase):
    def test_pergunta_sem_ferramentas_com_teto_e_fora_da_lista_de_processos(self):
        reply = self.claude.generate("pergunta secreta", 1)
        self.assertEqual((reply.text, reply.stop, reply.cost_usd), ("ola", "end", 0.0103))
        self.assertEqual((reply.prompt_tokens, reply.output_tokens), (1203, 6))
        (call,) = self.fake.calls
        args = call["args"]
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertEqual(args[args.index("--max-budget-usd") + 1], "0.0500")
        for flag in ("-p", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
            self.assertIn(flag, args)
        self.assertNotIn("secreta", " ".join(args))
        self.assertEqual(call["stdin"], "pergunta secreta")
        self.assertEqual(call["files"], [])
        self.assertNotIn(providers.KEY_VAR, call["env"])

    def test_teto_zero_desliga_e_nem_chama(self):
        off = ClaudeCode(0.0, 5, self.fake.env)
        self.assertEqual(off.probe().state, providers.DISABLED)
        for call in (lambda: off.generate("oi", 1), lambda: off.propose("oi")):
            self.assertEqual(self.fail_code(call), ("disabled", False))
        self.assertEqual(self.fake.calls, [])

    def test_estado_nao_faz_pergunta_nem_mostra_a_conta(self):
        status = self.claude.probe()
        self.assertEqual(status.state, providers.AUTHENTICATED)
        self.assertNotIn("pessoa@", repr(status))
        self.assertEqual([call["args"][0] for call in self.fake.calls], ["auth"])
        self.fake.plan("auth", {"loggedIn": False}, code=1)
        self.assertEqual(self.claude.probe().state, providers.AUTHENTICATION_REQUIRED)
        self.fake.plan("auth", "lixo")
        self.assertEqual(self.claude.probe().state, providers.FAILED)
        gone = ClaudeCode(0.05, 5, {"PATH": "/nao-existe"})
        self.assertEqual(gone.probe().state, providers.UNAVAILABLE)
        self.assertEqual(self.fail_code(lambda: gone.generate("oi", 1))[0], "unavailable")

    def test_falhas_viram_codigo_estavel(self):
        # Erro de API vem com subtype "success"; só `is_error` conta a verdade.
        api = {**SPOKEN, "is_error": True, "result": "segredo do pedido"}
        cases = [
            ({**api, "api_error_status": 401}, 1, ("auth", False)),
            ({**api, "api_error_status": 429}, 1, ("rate_limit", True)),
            ({**api, "api_error_status": 529}, 1, ("failed", True)),
            (api, 0, ("failed", False)),
            (SPOKEN, 1, ("failed", False)),
            ({**SPOKEN, "is_error": None}, 0, ("failed", False)),
            ({**api, "subtype": "error_max_budget_usd"}, 1, ("budget", False)),
            ({**SPOKEN, "result": " "}, 0, ("bad_response", False)),
            ([], 0, ("bad_response", False)),
            ("nao e json", 1, ("bad_response", False)),
            (json.dumps(SPOKEN) + " " * providers.MAX_REPLY_BYTES, 0, ("bad_response", False)),
        ]
        for out, code, expected in cases:
            with self.subTest(expected=expected, out=str(out)[:60]):
                self.fake.plan("ask", out, code)
                with self.assertRaises(ProviderError) as caught:
                    self.claude.generate("oi", 1)
                self.assertEqual((caught.exception.code, caught.exception.retry), expected)
                self.assertNotIn("segredo do pedido", str(caught.exception))

    def test_prazo(self):
        self.fake.plan("ask", SPOKEN, sleep=5)
        hurried = ClaudeCode(0.05, 0.5, self.fake.env)
        self.assertEqual(self.fail_code(lambda: hurried.generate("oi", 1)), ("timeout", False))

    @unittest.skipUnless(hasattr(os, "killpg"), "sem grupo de processos nesta plataforma")
    def test_prazo_ou_interrupcao_encerra_tambem_os_filhos(self):
        """`claude` costuma ser um script: parar só ele deixava a pergunta rodando e gastando."""
        box = self.fake.folder
        spent, started = box / "gasto", box / "comecou"
        child = (
            f"import time; open({str(started)!r}, 'w'); time.sleep(1); open({str(spent)!r}, 'w')"
        )
        (box / "claude").write_text(
            f"#!{sys.executable}\nimport subprocess, sys\n"
            f"subprocess.run([sys.executable, '-c', {child!r}])\n",
            encoding="utf-8",
        )

        def cut(*_args, **_kwargs):
            limit = time.monotonic() + 10
            while not started.exists() and time.monotonic() < limit:
                time.sleep(0.01)
            raise error

        for error in (subprocess.TimeoutExpired("claude", 1), KeyboardInterrupt()):
            with self.subTest(error=type(error).__name__):
                started.unlink(missing_ok=True)
                expected = (ProviderError, KeyboardInterrupt)
                with mock.patch.object(subprocess.Popen, "communicate", cut):
                    with self.assertRaises(expected):
                        self.claude.generate("oi", 1)
                self.assertTrue(started.exists())
                time.sleep(1.3)
                self.assertFalse(spent.exists(), "o filho continuou depois de parar")

    def test_teto_nunca_e_arredondado_para_cima_nem_para_zero(self):
        for limit, sent in ((0.00019, "0.0001"), (0.29, "0.2900"), (5, "5.0000")):
            with self.subTest(limit=limit):
                ClaudeCode(limit, 20, self.fake.env).generate("oi", 1)
                args = self.fake.calls[-1]["args"]
                self.assertEqual(args[args.index("--max-budget-usd") + 1], sent)
        count = len(self.fake.calls)
        tiny = ClaudeCode(0.00009, 20, self.fake.env)
        self.assertEqual(tiny.probe().state, providers.DISABLED)
        self.assertEqual(self.fail_code(lambda: tiny.generate("oi", 1))[0], "disabled")
        self.assertEqual(len(self.fake.calls), count)

    def test_custo_absurdo_fica_desconhecido(self):
        for raw in ("9" * 400, "Infinity", "NaN", "-1"):
            with self.subTest(raw=raw[:9]):
                self.fake.plan("ask", json.dumps(SPOKEN).replace("0.0103", raw))
                self.assertIsNone(self.claude.generate("oi", 1).cost_usd)

    def test_proposta_vem_do_campo_estruturado(self):
        self.fake.plan("ask", {**SPOKEN, "result": ACTION})
        self.assertEqual(self.fail_code(lambda: self.claude.propose("x"))[0], "bad_response")

    def test_medida_ausente_fica_desconhecida(self):
        self.fake.plan("ask", {**SPOKEN, "usage": None, "total_cost_usd": True})
        reply = self.claude.generate("oi", 1)
        got = (reply.prompt_tokens, reply.output_tokens, reply.cost_usd)
        self.assertEqual(got, (None, None, None))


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
        for kind in KINDS:
            self.assertIn(f"\n{kind}: ", _PROPOSE_PROMPT)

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
        args = {"text": text, "adapter": None, "yes": False, "share": False, "max_tokens": 5}
        args.update(values)
        with mock.patch.object(dialogue.facts, "measure_facts", lambda *_a: self.facts):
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
        self.assertEqual(mesh_tasks.open_queue(self.ctx.paths).list_tasks(), [])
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

    def test_celular_worker_de_pouca_memoria_tambem_pede_yes(self):
        self.facts = Facts("worker", True, 1500, 9000, 80, False, 30.0, 0, mem_total_mb=1900)
        with self.assertRaisesRegex(UserError, "pouca memória"):
            self.cli("ask")
        self.facts = Facts("worker", True, 1500, 9000, 80, False, 30.0, 0, mem_total_mb=3800)
        self.assertEqual(self.cli("ask"), 0)

    def test_claude_so_com_teto_e_share(self):
        extra = {"adapter": "claude", "env": self.fake.env, "max_tokens": None}
        with self.assertRaisesRegex(UserError, "--share"):
            self.cli("ask", **extra)
        with self.assertRaisesRegex(UserError, "--share"):
            self.cli("propose", **extra)
        with self.assertRaisesRegex(UserError, "desligado"):
            self.cli("ask", share=True, **extra)
        self.ctx.config.values["ai"]["claude_max_usd"] = 0.05
        with self.assertRaisesRegex(UserError, "--max-tokens não vale"):
            self.cli("ask", share=True, **{**extra, "max_tokens": 9})
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.cli("ask", share=True, **extra), 0)
        self.assertIn("custo estimado US$ 0.0103", self.lines[-1])

    def test_llama_fora_do_ar_nunca_chama_o_claude(self):
        self.ctx.config.values["ai"]["claude_max_usd"] = 0.05
        self.server.routes["/completion"] = (503, {})
        with self.assertRaises(UserError):
            self.cli("ask", share=True, env=self.fake.env)
        self.assertEqual(self.fake.calls, [])

    def test_limite_de_tokens(self):
        for value in (0, providers.MAX_TOKENS + 1):
            with self.assertRaisesRegex(UserError, "limite de tokens"):
                self.cli("ask", max_tokens=value)


if __name__ == "__main__":
    unittest.main()
