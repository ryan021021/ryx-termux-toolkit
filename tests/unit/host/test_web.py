"""Leitor de página dos agentes (ADR-0022): o que ele abre, recusa e devolve."""

from __future__ import annotations

import http.client
import unittest

from ryx.core.outcome import UserError
from ryx.host import web
from tests.unit.ai.test_providers import FakeServer

OUT = "93.184.216.34"


def answer(status=200, kind="text/html; charset=utf-8", body=b"", **headers):
    def reply(handler):
        handler.send_response(status)
        handler.send_header("Content-Type", kind)
        for name, value in headers.items():
            handler.send_header(name, value)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    return reply


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.addCleanup(self.server.close)
        self.asked = []

    def get(self, url="https://exemplo.com/a", resolver=None, timeout=5.0):
        def connect(host, address, limit):
            self.asked.append((host, address))
            return http.client.HTTPConnection(
                "127.0.0.1", self.server.http.server_port, timeout=limit
            )

        return web.fetch(url, resolver or (lambda _h, _p: [OUT]), connect, timeout)

    def test_so_o_texto_visivel(self):
        html = ("<title>Título</title><script>roubar()</script><style>x</style><p>Olá <b>mundo</b>"
                "</p><noscript>x</noscript><p>&eacute; isso</p>")  # fmt: skip
        self.server.routes["/a"] = answer(body=html.encode())
        self.assertEqual(self.get(), "Título\nOlá mundo\né isso")

    def test_rss_com_cdata(self):
        body = b"<rss><item><title><![CDATA[Not&iacute;cia <b>um</b>]]></title></item></rss>"
        self.server.routes["/a"] = answer(kind="application/rss+xml", body=body)
        self.assertIn("um", self.get())
        self.assertNotIn("CDATA", self.get())

    def test_endereco_que_nao_e_publico(self):
        refused = (
            "http://exemplo.com/", "https://exemplo.com:8443/", "https://a:b@exemplo.com/",
            "file:///etc/passwd", "https://localhost/", "https://127.0.0.1/", "https://[::1]/",
            "https://192.168.0.1/", "https://exemplo.com/a b", "https://", "x",
        )  # fmt: skip
        for url in refused:
            with self.subTest(url), self.assertRaises(UserError):
                self.get(url)
        self.assertEqual(self.asked, [])

    def test_nome_que_aponta_para_dentro_de_casa(self):
        for address in ("127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1",
                        "::1", "fe80::1%wlan0", "::ffff:192.168.0.1", "fd00::1", "224.0.0.1",
                        "0.0.0.0", "lixo"):  # noqa: S104  # fmt: skip
            with self.subTest(address), self.assertRaisesRegex(UserError, "não é público"):
                self.get(resolver=lambda _h, _p, one=address: [OUT, one])
        self.assertEqual(self.asked, [])

    def test_redireciona_poucas_vezes_e_confere_de_novo(self):
        self.server.routes["/a"] = answer(302, Location="https://interno.exemplo/b")
        inside = {"exemplo.com": [OUT], "interno.exemplo": ["10.0.0.9"]}
        with self.assertRaisesRegex(UserError, "não é público"):
            self.get(resolver=lambda host, _p: inside[host])
        self.server.routes["/a"] = answer(302, Location="http://exemplo.com/a")
        with self.assertRaisesRegex(UserError, "página inválida"):
            self.get()
        self.server.routes["/a"] = answer(302, Location="/a")
        with self.assertRaisesRegex(UserError, "redireciona demais"):
            self.get()

    def test_tamanho_tipo_erro_e_prazo(self):
        self.server.routes["/a"] = answer(kind="text/plain", body=b"x" * (web.MAX_BYTES + 5000))
        self.assertLessEqual(len(self.get()), web.MAX_BYTES)
        self.server.routes["/a"] = answer(kind="application/zip", body=b"PK")
        with self.assertRaisesRegex(UserError, "não é uma página de texto"):
            self.get()
        self.server.routes["/a"] = answer(500)
        with self.assertRaisesRegex(UserError, "HTTP 500"):
            self.get()

        def slow(handler):
            import time

            time.sleep(0.6)
            handler.close_connection = True

        self.server.routes["/a"] = slow
        with self.assertRaisesRegex(UserError, "não consegui abrir"):
            self.get(timeout=0.3)


if __name__ == "__main__":
    unittest.main()
