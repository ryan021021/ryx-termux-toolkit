"""Adaptador llama contra um `llama-server` de verdade.

Opcional: precisa de RYX_TEST_LLAMA_SERVER (o binário) e RYX_TEST_GGUF (um modelo). Sem os dois, o
teste pula, e isso conta como NOT RUN, não como PASS.
"""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import tempfile
import time
import unittest

from ryx.ai import providers
from ryx.ai.adapters.llama import LlamaServer
from ryx.ai.providers import ProviderError

SERVER, MODEL = os.environ.get("RYX_TEST_LLAMA_SERVER"), os.environ.get("RYX_TEST_GGUF")


@unittest.skipUnless(SERVER and MODEL, "sem RYX_TEST_LLAMA_SERVER e RYX_TEST_GGUF")
class LlamaServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        cls.url, cls.key = f"http://127.0.0.1:{port}", secrets.token_hex(16)
        log = tempfile.TemporaryFile()
        cls.addClassCleanup(log.close)
        proc = subprocess.Popen(  # noqa: S603
            [SERVER, "-m", MODEL, "--host", "127.0.0.1", "--port", str(port), "-c", "512"],
            env={**os.environ, "LLAMA_API_KEY": cls.key},
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        cls.addClassCleanup(proc.wait, 10)
        cls.addClassCleanup(proc.terminate)
        cls.llama = LlamaServer(cls.url, 60, cls.key)
        deadline = time.monotonic() + 60
        while cls.llama.probe().state != providers.HEALTHY:
            if time.monotonic() > deadline or proc.poll() is not None:
                log.seek(0)
                raise AssertionError(log.read()[-2000:].decode("utf-8", "replace"))
            time.sleep(0.1)

    def test_estado_e_geracao(self):
        self.assertEqual(self.llama.probe().context_tokens, 512)
        reply = self.llama.generate("oi", 8)
        self.assertLessEqual(reply.output_tokens, 8)
        self.assertIn(reply.stop, ("end", "limit"))

    def test_proposta_sai_no_formato(self):
        try:
            action = providers.parse_action(self.llama.propose("confira a config").text)
        except ProviderError as exc:  # modelo ruim pode propor caminho recusado, mas nunca passa
            self.assertEqual(exc.code, "bad_response")
        else:
            self.assertIn(action.kind, providers.action_schema()["properties"]["kind"]["enum"])

    def test_prazo_curto_nao_trava_o_servidor(self):
        impatient = LlamaServer(self.url, 0.001, self.key)
        with self.assertRaises(ProviderError) as caught:
            impatient.generate("oi", 400)
        self.assertEqual((caught.exception.code, caught.exception.retry), ("timeout", True))
        self.assertIsNotNone(self.llama.generate("oi", 2).text)

    def test_sem_chave_e_contexto_estourado(self):
        keyless = LlamaServer(self.url, 10)
        self.assertEqual(keyless.probe().state, providers.AUTHENTICATION_REQUIRED)
        with self.assertRaises(ProviderError) as caught:
            self.llama.generate("a " * 900, 4)
        self.assertEqual(caught.exception.code, "too_large")


if __name__ == "__main__":
    unittest.main()
