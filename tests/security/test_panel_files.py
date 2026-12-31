"""Arquivos pelo painel: envio, download e as mesmas conferências de origem das outras rotas."""

from __future__ import annotations

import http.client
import json
import socket
from unittest import mock

from ryx.dashboard import guard, panel
from ryx.host import files
from tests.helpers import IS_WINDOWS
from tests.security.test_panel_http import PanelServerCase

QUERY = "?shelf=arquivos&path="


class FilesHttpTest(PanelServerCase):
    def upload(self, path, data, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        base = {
            "Host": f"127.0.0.1:{self.port}",
            "Origin": f"http://127.0.0.1:{self.port}",
            "Cookie": f"ryx_painel_{self.port}={self.server.session}",
            "X-Ryx-CSRF": self.server.csrf,
            "Content-Type": "application/octet-stream",
        }
        merged = {k: v for k, v in {**base, **headers}.items() if v is not None}
        connection.request("POST", guard.UPLOAD + QUERY + path, body=data, headers=merged)
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read())

    def order(self, url, **data):
        status, _, body = self.post(data, path=url)
        return status, json.loads(body)

    def test_ida_e_volta_identica(self):
        data = bytes(range(256)) * 4096
        self.assertEqual(self.upload("a%20b.bin", data)[0], 200)
        status, headers, body = self.ask("GET", f"/baixar{QUERY}a%20b.bin")
        self.assertEqual((status, body), (200, data))
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertTrue(headers["Content-Disposition"].startswith("attachment;"))

    def test_pagina_guardada_nunca_abre_e_nome_nao_injeta_cabecalho(self):
        quote = "" if IS_WINDOWS else "%22"  # o Windows não aceita aspas em nome
        name = f"x{quote}%3B%20f%C3%A9.html"
        self.assertEqual(self.upload(name, b"<script>1</script>")[0], 200)
        _, headers, _ = self.ask("GET", f"/baixar{QUERY}{name}")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn('"', headers["Content-Disposition"])
        self.assertEqual(self.upload("a%0d%0ab", b"x")[0], 409)

    def test_envio_sem_sessao_origem_ou_prova_nao_grava(self):
        cases = [({"Cookie": None}, 401), ({"Origin": "http://mal.example"}, 403),
                 ({"X-Ryx-CSRF": "x"}, 403), ({"Host": "mal.example"}, 403),
                 ({"Content-Type": "text/plain"}, 415)]  # fmt: skip
        for headers, expected in cases:
            with self.subTest(headers):
                self.assertEqual(self.upload("x", b"x", **headers)[0], expected)
        self.assertEqual(files.listing(self.ctx.paths, "arquivos", "")["items"], [])

    def test_baixar_pede_sessao_e_nao_atende_outro_site(self):
        self.upload("x", b"segredo")
        self.assertEqual(self.ask("GET", f"/baixar{QUERY}x", session=False)[0], 401)
        cross = {"Host": f"127.0.0.1:{self.port}", "Sec-Fetch-Site": "cross-site"}
        self.assertEqual(self.ask("GET", f"/baixar{QUERY}x", headers=cross)[0], 403)
        for path in ("../../config/config.toml", "%2e%2e/x", "nada"):
            self.assertEqual(self.ask("GET", f"/baixar{QUERY}{path}")[0], 409)

    def test_conexao_que_cai_no_meio_nao_deixa_arquivo_e_solta_a_vaga(self):
        for _ in range(panel.MAX_TRANSFERS + 1):
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
                head = (
                    f"POST {guard.UPLOAD}{QUERY}meio HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n"
                    f"Origin: http://127.0.0.1:{self.port}\r\nContent-Length: 1000\r\n"
                    f"Cookie: ryx_painel_{self.port}={self.server.session}\r\n"
                    f"X-Ryx-CSRF: {self.server.csrf}\r\n"
                    "Content-Type: application/octet-stream\r\n\r\nmetade"
                )
                sock.sendall(head.encode())
                sock.shutdown(socket.SHUT_WR)
                sock.recv(100)
        self.assertEqual(self.upload("ok", b"x")[0], 200)
        names = [i["name"] for i in files.listing(self.ctx.paths, "arquivos", "")["items"]]
        self.assertEqual(names, ["ok"])

    def test_envio_demais_ao_mesmo_tempo_e_recusado(self):
        for _ in range(panel.MAX_TRANSFERS):
            self.server.transfers.acquire()
        self.assertEqual(self.upload("x", b"x")[0], 503)

    def test_editar_criar_mover_apagar_e_voltar(self):
        where = {"shelf": "arquivos"}
        self.assertEqual(self.order("/api/files/make", path="p", **where)[0], 200)
        status, found = self.order("/api/files/save", path="p/n.txt", text="olá", base="", **where)
        self.assertEqual(status, 200)
        read = json.loads(self.ask("GET", f"/api/files/read{QUERY}p/n.txt")[2])
        self.assertEqual((read["text"], read["base"]), ("olá", found["base"]))
        self.assertEqual(
            self.order("/api/files/save", path="p/n.txt", text="x", base="", **where)[0], 409
        )
        self.assertEqual(self.order("/api/files/move", path="p/n.txt", target="m", **where)[0], 200)
        ident = self.order("/api/files/trash", path="m", **where)[1]["id"]
        state = json.loads(self.ask("GET", "/api/files")[2])
        self.assertEqual([item["id"] for item in state["trash"]], [ident])
        self.assertEqual(self.order("/api/files/restore", id=ident, **where)[1], {"path": "m"})
        self.assertEqual(self.order("/api/files/trash", path="x", shelf="projetos")[0], 409)

    def test_modulo_desligado_fecha_tudo(self):
        flags = {"files": False}
        with mock.patch.object(self.server.service, "_settings", lambda: (self.ctx, flags, None)):
            self.assertEqual(self.upload("x", b"x")[0], 409)
            self.assertEqual(self.ask("GET", "/api/files")[0], 409)
            self.assertEqual(self.ask("GET", f"/baixar{QUERY}x")[0], 409)
