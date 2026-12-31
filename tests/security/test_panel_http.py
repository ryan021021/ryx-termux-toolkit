"""Servidor do painel de verdade, numa porta livre, atacado por HTTP e por socket cru."""

from __future__ import annotations

import http.client
import json
import re
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

from ryx.dashboard import panel, panel_actions
from ryx.dashboard.panel import PanelServer
from ryx.dashboard.panel_data import Service
from ryx.host import services
from ryx.modules import server as server_module
from ryx.network import guests, mesh, mesh_tasks, panel_app
from ryx.work.taskqueue import open_queue
from tests.helpers import IS_WINDOWS, REPO, make_ctx, write
from tests.unit.host.test_services import FakeSv
from tests.unit.network.test_mesh import fake_identity, key_line

HOSTILE = '<img src=x onerror=alert(1)>"\u202e\x1b[2J'
STATIC = REPO / "src" / "ryx" / "static"
SCRIPTS = ("panel.js", "panel-store.js", "panel-mesh.js", "panel-hub.js")


class PanelServerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ctx, _ = make_ctx(Path(self._tmp.name))
        write(self.ctx.paths.config_dir / "a.txt", "oi")
        self.queue = open_queue(self.ctx.paths)
        self.server = PanelServer(Service(self.ctx, {"PATH": ""}))
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port
        self.cookie = f"ryx_painel_{self.port}={self.server.session}"

    def ask(self, method, path, body=None, headers=None, session=True):
        base = {"Host": f"127.0.0.1:{self.port}"}
        if session:
            base["Cookie"] = self.cookie
        merged = {k: v for k, v in {**base, **(headers or {})}.items() if v is not None}
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in merged.items():
                conn.putheader(name, value)
            if body is not None:
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body)
            reply = conn.getresponse()
            return reply.status, dict(reply.getheaders()), reply.read()
        finally:
            conn.close()

    def raw(self, data, wait=10.0):
        """Manda bytes crus e devolve tudo o que voltar até fechar."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=wait) as sock:
            sock.sendall(data)
            found = b""
            while chunk := sock.recv(65536):
                found += chunk
            return found

    def post(self, data, headers=None, session=True, path="/api/tasks/cancel"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        base = {
            "Origin": f"http://127.0.0.1:{self.port}",
            "X-Ryx-CSRF": self.server.csrf,
            "Content-Type": "application/json",
        }
        return self.ask("POST", path, body, {**base, **(headers or {})}, session)

    def queued(self):
        return self.queue.submit("checksum", {"path": "a.txt"})["id"]


class VisitorTest(PanelServerCase):
    """O painel aberto por outro aparelho da rede, por túnel (ADR-0034)."""

    PC = "a" * 16
    THERE = 40123

    def setUp(self):
        super().setUp()
        self.paths = self.ctx.paths
        self.server.visits = self.paths
        fake_identity(self.paths)
        line = key_line()
        print_of = mesh.parse_public_key(line).fingerprint
        plan = mesh.plan_pair(self.paths, self.PC, "computador", line, print_of)
        mesh.apply_pair(self.paths, self.paths.home, plan, "cmd")
        mesh_tasks.grant(self.paths, self.PC, mesh_tasks.PANEL)

    def far(self, method, path, body=None, cookie=None, port=None, **more):
        port = port or self.THERE
        head = {"Host": f"127.0.0.1:{port}", "Cookie": cookie}
        if method == "POST":
            head |= {
                "Origin": f"http://127.0.0.1:{port}",
                "X-Ryx-CSRF": self.server.csrf,
                "Content-Type": "application/json",
            }
            body = json.dumps(body).encode()
        return self.ask(method, path, body, {**head, **more}, session=False)

    def entered(self):
        token = guests.issue(self.paths, self.PC, self.THERE)
        status, headers, _ = self.far("GET", f"/?token={token}")
        self.assertEqual(status, 303)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        return headers["Set-Cookie"].split(";")[0], token

    def test_entra_uma_vez_e_ve_o_painel(self):
        cookie, token = self.entered()
        self.assertTrue(cookie.startswith(f"ryx_painel_{self.THERE}="))
        self.assertNotIn(self.server.session, cookie)
        status, _, body = self.far("GET", "/api/state", cookie=cookie)
        self.assertEqual((status, json.loads(body)["visiting"]), (200, True))
        self.assertFalse(json.loads(self.ask("GET", "/api/state")[2])["visiting"])
        self.assertEqual(self.far("GET", f"/?token={token}")[0], 401)

    def test_sem_convite_a_porta_de_fora_nao_existe(self):
        self.assertEqual(self.far("GET", "/")[0], 403)
        guests.issue(self.paths, self.PC, self.THERE)
        self.assertEqual(self.far("GET", "/")[0], 401)
        self.assertEqual(self.far("GET", "/", port=self.THERE + 1)[0], 403)
        self.assertEqual(self.far("GET", "/", Host=f"evil.example:{self.THERE}")[0], 403)
        self.server.visits = None
        self.assertEqual(self.far("GET", "/")[0], 403)

    def test_a_sessao_de_um_lado_nao_serve_no_outro(self):
        cookie, _ = self.entered()
        value = cookie.split("=", 1)[1]
        local = f"ryx_painel_{self.port}={value}"
        self.assertEqual(self.ask("GET", "/api/state", headers={"Cookie": local})[0], 401)
        stolen = f"ryx_painel_{self.THERE}={self.server.session}"
        self.assertEqual(self.far("GET", "/api/state", cookie=stolen)[0], 401)
        guests.issue(self.paths, self.PC, self.THERE + 1)
        moved = f"ryx_painel_{self.THERE + 1}={value}"
        found = self.far("GET", "/api/state", cookie=moved, port=self.THERE + 1)
        self.assertEqual(found[0], 401)

    def test_tirar_a_permissao_derruba_na_hora(self):
        cookie, _ = self.entered()
        self.assertEqual(self.far("GET", "/api/state", cookie=cookie)[0], 200)
        mesh_tasks.deny(self.paths, self.PC, mesh_tasks.PANEL)
        self.assertEqual(self.far("GET", "/api/state", cookie=cookie)[0], 401)
        body = {"id": self.queued()}
        self.assertEqual(self.far("POST", "/api/tasks/cancel", body, cookie)[0], 401)

    def test_quem_vem_de_fora_nao_mexe_em_quem_entra(self):
        cookie, _ = self.entered()
        self.assertEqual(self.far("GET", "/api/mesh/join", cookie=cookie)[0], 403)
        for path in ("/api/mesh/invite", "/api/mesh/answer", "/api/mesh/enter"):
            with self.subTest(path):
                self.assertEqual(self.far("POST", path, {}, cookie)[0], 403)
        known = set(panel_actions.ACTIONS)
        for action in panel.ONLY_HERE:
            with self.subTest(action):
                sent = {"action": action, "peer": self.PC, "kind": "painel"}
                self.assertEqual(self.far("POST", "/api/run", sent, cookie)[0], 403)
        self.assertLessEqual(set(panel.ONLY_HERE) - {"app.logout"}, known)

    def test_controla_de_longe_com_as_mesmas_travas(self):
        cookie, _ = self.entered()
        body = {"id": self.queued()}
        near = {"Origin": f"http://127.0.0.1:{self.port}"}
        self.assertEqual(self.far("POST", "/api/tasks/cancel", body, cookie, **near)[0], 403)
        wrong = {"X-Ryx-CSRF": "x"}
        self.assertEqual(self.far("POST", "/api/tasks/cancel", body, cookie, **wrong)[0], 403)
        self.assertEqual(self.far("POST", "/api/tasks/cancel", body, cookie)[0], 200)


class SessionTest(PanelServerCase):
    def test_so_escuta_no_loopback(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        for host in ("0.0.0.0", "", "::", "localhost", "192.168.0.2"):  # noqa: S104
            with self.subTest(host), self.assertRaises(ValueError):
                PanelServer(Service(self.ctx, {}), 0, host)

    def test_sem_sessao_nada_aparece(self):
        for path in ("/", "/panel.js", "/panel.css", *panel.READ_PATHS, "/nada"):
            for cookie in (None, f"ryx_painel_{self.port}=", f"ryx_painel_{self.port}=errado"):
                with self.subTest(path, cookie=cookie):
                    status, _, body = self.ask(
                        "GET", path, headers={"Cookie": cookie}, session=False
                    )
                    self.assertEqual(status, 401)
                    self.assertNotIn(self.server.csrf.encode(), body)

    def test_token_errado_nao_entra_nem_gasta_o_certo(self):
        entry = self.server.entry_url.split("?", 1)[1]
        wrong = ("token=errado", "token=", "x=1", "token=%ff%00", "&".join(["a=1"] * 50))
        for query in wrong:
            with self.subTest(query):
                status, headers, _ = self.ask("GET", f"/?{query}", session=False)
                self.assertEqual(status, 401)
                self.assertNotIn("Set-Cookie", headers)
        self.assertEqual(self.ask("GET", f"/?{entry}", session=False)[0], 303)

    def test_token_vale_uma_vez_e_sai_do_endereco(self):
        path = self.server.entry_url.removeprefix(self.server.origin)
        status, headers, body = self.ask("GET", path, session=False)
        self.assertEqual((status, headers["Location"], body), (303, "/painel", b""))
        cookie = headers["Set-Cookie"]
        for flag in ("HttpOnly", "SameSite=Lax", "Path=/"):
            self.assertIn(flag, cookie.split("; "))
        self.assertNotIn(path.split("=", 1)[1], cookie)
        jar = {"Cookie": cookie.split(";")[0]}
        self.assertEqual(self.ask("GET", "/api/state", headers=jar, session=False)[0], 200)
        self.assertEqual(self.ask("GET", path, session=False)[0], 401)
        self.assertEqual(self.ask("GET", path, headers=jar, session=False)[0], 303)

    def test_segredos_mudam_a_cada_execucao(self):
        with PanelServer(Service(self.ctx, {})) as other:
            pairs = (
                (other.session, self.server.session),
                (other.csrf, self.server.csrf),
                (other.entry_url.split("=")[1], self.server.entry_url.split("=")[1]),
            )
            values = [value for pair in pairs for value in pair]
        self.assertEqual(len(set(values)), 6)
        self.assertTrue(all(len(value) >= 43 for value in values))

    def test_host_que_nao_e_o_do_painel_e_recusado(self):
        for host in (
            None,
            "",
            "evil.example",
            f"evil.example:{self.port}",
            f"localhost:{self.port}",
            "127.0.0.1",
            f"127.0.0.1:{self.port}.evil.example",
        ):
            with self.subTest(host):
                self.assertEqual(self.ask("GET", "/api/state", headers={"Host": host})[0], 403)

    def test_dois_hosts_sao_recusados(self):
        good = f"Host: 127.0.0.1:{self.port}\r\n"
        data = f"GET /api/state HTTP/1.1\r\n{good}Host: evil\r\nCookie: {self.cookie}\r\n\r\n"
        self.assertIn(b" 403 ", self.raw(data.encode()).splitlines()[0])

    def test_origem_de_fora_e_recusada_ate_na_leitura(self):
        other = f"http://127.0.0.1:{self.port + 1 if self.port < 65535 else 1024}"
        for origin in ("http://evil.example", "null", f"https://127.0.0.1:{self.port}", other):
            with self.subTest(origin):
                status, headers, _ = self.ask("GET", "/api/state", headers={"Origin": origin})
                self.assertEqual(status, 403)
                self.assertNotIn("Access-Control-Allow-Origin", headers)
        for site in ("cross-site", "same-site"):
            headers = {"Sec-Fetch-Site": site}
            self.assertEqual(self.ask("GET", "/api/state", headers=headers)[0], 403)


class HeadersTest(PanelServerCase):
    def test_toda_resposta_leva_os_cabecalhos_de_seguranca(self):
        cases = [
            ("GET", "/", True),
            ("GET", "/panel.js", True),
            ("GET", "/api/state", True),
            ("GET", "/nada", True),
            ("GET", "/", False),
            ("PUT", "/", True),
        ]
        for method, path, session in cases:
            with self.subTest(method, path=path):
                _, headers, _ = self.ask(method, path, session=session)
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(headers["X-Frame-Options"], "DENY")
                self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
                self.assertEqual(headers["Server"], "ryx")
                self.assertFalse([h for h in headers if h.lower().startswith("access-control")])
                policy = headers["Content-Security-Policy"]
                self.assertIn("default-src 'none'", policy)
                self.assertIn("frame-ancestors 'none'", policy)
                self.assertNotIn("unsafe", policy)
                self.assertNotIn("http", policy)

    def test_arquivos_sem_nada_inline_nem_de_fora(self):
        page = (STATIC / "panel.html").read_text(encoding="utf-8")
        self.assertNotRegex(page, r"(?i)\son\w+=|style=|<style|javascript:")
        inside = re.findall(r"<script[^>]*>(.*?)</script>", page, re.S)
        self.assertEqual(inside, [""] * len(SCRIPTS))
        self.assertEqual(sorted(SCRIPTS), sorted(x.name for x in STATIC.glob("*.js")))
        for file in STATIC.glob("panel*"):
            self.assertNotRegex(file.read_text(encoding="utf-8"), r"(?i)https?://|url\(|@import")
        script = self.scripts()
        for sink in ("innerHTML", "outerHTML", "insertAdjacent", "document.write", "eval("):
            self.assertNotIn(sink, script)

    @staticmethod
    def scripts():
        return "\n".join((STATIC / name).read_text(encoding="utf-8") for name in SCRIPTS)

    def test_script_so_mexe_no_que_existe_na_pagina(self):
        page, script = (STATIC / "panel.html").read_text(encoding="utf-8"), self.scripts()
        ids = re.findall(r'\bid="([^"]+)"', page)
        self.assertEqual(len(ids), len(set(ids)))
        used = set(re.findall(r'(?:\$|badge)\("([a-z-]+)"', script))
        made = {f"e-{name}" for name in re.findall(r'\btick\("([a-z]+)"', script)}
        self.assertEqual(used - set(ids) - made, set())
        self.assertEqual(set(re.findall(r'href="#(i-[a-z]+)"', page)) - set(ids), set())
        icons = re.findall(r'\bicon\("([a-z]+)"\)|\blane\("[^"]+", "([a-z]+)"', script)
        self.assertEqual({f"i-{a or b}" for a, b in icons} - set(ids), set())

    def test_endereco_comprido_nao_alarga_a_pagina(self):
        """No Galaxy A15, um endereço sem quebra alargou a tela e cortou janela e barra."""
        style = (STATIC / "panel.css").read_text(encoding="utf-8")
        [word] = re.findall(r"^\.word \{([^}]*)\}", style, re.M)
        self.assertIn("overflow-wrap: anywhere", word)
        self.assertNotIn("nowrap", word)
        self.assertRegex(style, r"#acao, #ficha \{ width: 100%;[^}]*height: 100dvh")

    def test_so_o_login_segue_sem_outra_pergunta(self):
        """Toda ação que grava mostra a simulação e espera; entrar numa conta é a única exceção."""
        script = self.scripts()
        self.assertEqual(len(re.findall(r"launch\((?:\w+\.)+plan\)", script)), 2)
        self.assertIn('const LOGINS = ["accounts.login", "accounts.code"];', script)
        self.assertRegex(
            script, r"if \(LOGINS\.includes\(mine\.item\.id\) && [^\n]*launch\(mine\.job\.plan\)"
        )

    def test_os_dois_scripts_nao_declaram_o_mesmo_nome(self):
        """Eles dividem o mesmo espaço: nome repetido derruba o segundo inteiro."""
        names = re.findall(r"^(?:async )?(?:const|let|function|class) (\w+)", self.scripts(), re.M)
        self.assertEqual(sorted(names), sorted(set(names)))

    def test_todo_botao_da_pagina_e_do_script_tem_acao(self):
        page, script = (STATIC / "panel.html").read_text(encoding="utf-8"), self.scripts()
        used = set(re.findall(r'data-do="([^"]+)"', page))
        used |= set(re.findall(r'\bdoing\("([^"]+)"', script))
        self.assertGreater(len(used), 50)
        self.assertEqual(used - set(panel_actions.ACTIONS), set())

    def test_toda_secao_desenhada_tem_lugar_na_pagina(self):
        page = (STATIC / "panel.html").read_text(encoding="utf-8")
        script = self.scripts()
        drawn = set(re.findall(r'\bdraw\("([a-z]+)"', script))
        self.assertEqual(drawn, set(re.findall(r'data-body="([a-z]+)"', page)))
        views = re.findall(r'"([a-z]+)"', re.search(r"const VIEWS = \[(.*?)\]", script)[1])
        self.assertEqual(views, re.findall(r'class="view" id="v-([a-z]+)"', page))
        for view in views:
            self.assertIn(f'href="#{view}"', page)

    def test_politica_so_se_le(self):
        for path in ("/api/policy", "/api/routines", "/api/modules", "/api/mesh/grant"):
            with self.subTest(path):
                self.assertEqual(self.post({"id": "x"}, path=path)[0], 404)

    def test_chave_guardada_na_config_nao_sai_no_estado(self):
        secret = "sk-" + "a1B2" * 8
        write(self.ctx.paths.user_config, f'[ai]\nllama_url = "{secret}"\n')
        write(self.ctx.paths.config_dir / "modules.toml", f'[modules]\n"{secret}" = true\n')
        body = self.ask("GET", "/api/state")[2]
        self.assertEqual(json.loads(body)["policy"]["status"], "error")
        self.assertNotIn(secret.encode(), body)

    def test_metodo_nao_suportado(self):
        for method in ("PUT", "DELETE", "HEAD", "OPTIONS", "TRACE", "XYZZY"):
            with self.subTest(method):
                status, headers, _ = self.ask(method, "/api/state")
                self.assertEqual((status, headers["Allow"]), (405, "GET, POST"))
        self.assertEqual(self.ask("GET", "/api/tasks/cancel")[0], 405)
        self.assertEqual(self.post({}, path="/api/state")[0], 405)

    def test_catalogo_so_se_le(self):
        status, _headers, body = self.ask("GET", "/api/commands")
        self.assertEqual(status, 200)
        self.assertIn("ryx doctor", [item["command"] for item in json.loads(body)["items"]])
        self.assertEqual(self.post({"command": "ryx doctor"}, path="/api/commands")[0], 405)

    def test_caminho_so_da_lista(self):
        for path in ("/../panel.py", "/static/panel.js", "/panel.js/", "//x", "/%2e%2e/x"):
            with self.subTest(path):
                self.assertEqual(self.ask("GET", path)[0], 404)

    def test_texto_hostil_sai_so_como_dado(self):
        task_id = self.queued()
        data = json.loads(self.queue.path.read_text())
        data["tasks"][0]["error"] = HOSTILE + " password=segredo1"
        self.queue.path.write_text(json.dumps(data))
        write(self.ctx.paths.log_file, HOSTILE + "\n")
        status, headers, body = self.ask("GET", "/api/state")
        self.assertEqual(
            (status, headers["Content-Type"]), (200, "application/json; charset=utf-8")
        )
        error = json.loads(body)["tasks"]["items"][0]["error"]
        self.assertTrue(error.startswith('<img src=x onerror=alert(1)>"? password='), error)
        self.assertNotIn("\x1b", error)
        self.assertNotIn("[2J", error)
        self.assertNotIn(b"segredo1", body)
        self.assertNotIn(task_id.encode(), self.ask("GET", "/")[2])

    def test_erro_interno_sem_detalhe(self):
        with (
            mock.patch.object(self.server.service, "snapshot", side_effect=KeyError("/segredo")),
            mock.patch.object(self.ctx.logger, "error") as log,
        ):
            status, _, body = self.ask("GET", "/api/state")
        self.assertEqual((status, json.loads(body)), (500, {"error": "erro interno do painel"}))
        self.assertNotIn("segredo", str(log.call_args))


class WriteTest(PanelServerCase):
    def setUp(self):
        super().setUp()
        self.task = self.queued()

    def state(self):
        return self.queue.get(self.task)["state"]

    def test_simula_e_depois_cancela(self):
        status, _, body = self.post({"id": self.task})
        self.assertEqual((status, self.state()), (200, "QUEUED"))
        plan = json.loads(body)["plan"]
        status, _, body = self.post({"id": self.task, "plan": plan})
        self.assertEqual((status, self.state()), (200, "CANCELLED"))
        status, _, body = self.post({"id": self.task, "plan": plan})
        self.assertEqual(status, 409)
        self.assertIn("CANCELLED", json.loads(body)["error"])

    def test_post_sem_cada_prova_nao_cancela(self):
        plan = json.loads(self.post({"id": self.task})[2])["plan"]
        good = {"id": self.task, "plan": plan}
        cases = {
            "sem csrf": ({"X-Ryx-CSRF": None}, True, 403),
            "csrf errado": ({"X-Ryx-CSRF": "x"}, True, 403),
            "csrf da sessão": ({"X-Ryx-CSRF": self.server.session}, True, 403),
            "sem origem": ({"Origin": None}, True, 403),
            "outra origem": ({"Origin": "http://evil.example"}, True, 403),
            "outro host": ({"Host": f"evil.example:{self.port}"}, True, 403),
            "outra porta": ({"Sec-Fetch-Site": "same-site"}, True, 403),
            "sem sessão": ({}, False, 401),
            "formulário": ({"Content-Type": "text/plain"}, True, 415),
        }
        for name, (headers, session, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.post(good, headers, session)[0], expected)
                self.assertEqual(self.state(), "QUEUED")
        self.assertEqual(self.post(good)[0], 200)

    def test_corpo_malformado(self):
        bad = [
            b"",
            b"{",
            b"[" * 900,
            b"\xff",
            [],
            {},
            {"id": 1},
            {"id": "../../x"},
            {"id": self.task + "\n"},
            {"id": self.task, "plan": None},
            {"id": self.task, "plan": "x"},
            {"id": self.task, "apply": True},
        ]
        for body in bad:
            with self.subTest(body):
                self.assertEqual(self.post(body)[0], 400)
        self.assertEqual(self.state(), "QUEUED")


@unittest.skipIf(IS_WINDOWS, "runit só existe no Termux")
class ServiceWriteTest(PanelServerCase):
    """ADR-0014: o painel manda em serviço que existe e não cadastra programa."""

    ACTION, LOG = "/api/server/action", "/api/server/log?name="

    def setUp(self):
        super().setUp()
        prefix = Path(self._tmp.name) / "usr"
        root = prefix / "var" / "service"
        root.mkdir(parents=True)
        self.sv = FakeSv(root)
        self.unit = services.Runit(prefix, self.sv, which=lambda c: c, sleep=lambda _s: None)
        self.unit.create("site", ["/bin/true"], prefix)
        patcher = mock.patch.object(server_module, "runit", lambda _ctx, _status=None: self.unit)
        patcher.start()
        self.addCleanup(patcher.stop)

    def order(self, **data):
        status, _, body = self.post(data, path=self.ACTION)
        return status, json.loads(body)

    def test_simula_e_depois_liga(self):
        status, found = self.order(name="site", action="start")
        self.assertEqual((status, found["applied"], self.sv.up), (200, False, {}))
        status, found = self.order(name="site", action="start", plan=found["plan"])
        self.assertEqual((status, found["applied"], list(self.sv.up)), (200, True, ["site"]))

    def test_plano_velho_ou_de_outra_acao_nao_vale(self):
        plan = self.order(name="site", action="start")[1]["plan"]
        self.assertEqual(self.order(name="site", action="enable", plan=plan)[0], 409)
        self.order(name="site", action="start", plan=plan)
        self.assertEqual(self.order(name="site", action="start", plan=plan)[0], 409)
        self.assertFalse(self.unit.info("site").enabled)

    def test_sem_prova_nao_liga(self):
        plan = self.order(name="site", action="start")[1]["plan"]
        good = {"name": "site", "action": "start", "plan": plan}
        for headers, session in (
            ({"X-Ryx-CSRF": None}, True),
            ({"Origin": "http://evil.example"}, True),
            ({}, False),
        ):
            with self.subTest(headers):
                status = self.post(good, headers, session, path=self.ACTION)[0]
                self.assertIn(status, (401, 403))
        self.assertEqual(self.sv.up, {})

    def test_nao_cadastra_nem_aceita_campo_ou_acao_de_fora(self):
        bad = [
            {"name": "site", "action": "create"},
            {"name": "site", "action": "remove"},
            {"name": "site", "action": "exit"},
            {"name": "../site", "action": "start"},
            {"name": "site\n", "action": "start"},
            {"name": "site", "action": "start", "command": "id"},
            {"name": "site"},
        ]
        for data in bad:
            with self.subTest(data):
                self.assertEqual(self.order(**data)[0], 400)
        self.assertEqual(self.order(name="outro", action="start")[0], 409)
        self.assertEqual(self.sv.up, {})

    def test_modulo_desligado_fecha_a_acao_e_o_registro(self):
        write(self.ctx.paths.config_dir / "modules.toml", "[modules]\nserver = false\n")
        self.assertEqual(self.order(name="site", action="start")[0], 409)
        self.assertEqual(self.ask("GET", self.LOG + "site")[0], 409)

    def test_registro_sai_mascarado_e_so_de_servico(self):
        secret = "sk-" + "a1B2" * 8
        write(self.unit.logs / "site" / "current", f"{HOSTILE} {secret}\n")
        status, _, body = self.ask("GET", self.LOG + "site")
        self.assertEqual(status, 200)
        self.assertNotIn(secret, body.decode())
        self.assertNotIn("\x1b", json.loads(body)["lines"][0])
        for name in ("..%2F..%2Fetc", "outro", "", "site%00"):
            with self.subTest(name):
                self.assertEqual(self.ask("GET", self.LOG + name)[0], 409)
        self.assertEqual(self.ask("GET", self.LOG + "site", session=False)[0], 401)


class ActionTest(PanelServerCase):
    """ADR-0012: a página manda o nome de uma ação da lista, nunca um comando."""

    def order(self, path, data, **options):
        status, _, body = self.post(data, path=path, **options)
        return status, json.loads(body)

    def test_nenhum_caminho_novo_aceita_pedido_sem_prova(self):
        bodies = {
            "/api/run": {"action": "tasks.submit", "kind": "checksum", "path": "a.txt"},
            "/api/jobs/stop": {"id": "0" * 16},
            "/api/chat/send": {"adapter": "rules", "text": "oi", "share": "no", "heavy": "no"},
            "/api/chat/clear": {},
            "/api/background/clear": {},
        }
        for path, data in bodies.items():
            for headers, session, expected in (
                ({"X-Ryx-CSRF": None}, True, 403),
                ({"Origin": "http://evil.example"}, True, 403),
                ({}, False, 401),
                ({"Content-Type": "text/plain"}, True, 415),
            ):
                with self.subTest(path, headers=headers):
                    self.assertEqual(self.post(data, headers, session, path=path)[0], expected)
            self.assertEqual(self.ask("GET", path)[0], 405)
        self.assertEqual(json.loads(self.ask("GET", "/api/jobs")[2]), {"items": []})
        self.assertEqual(json.loads(self.ask("GET", "/api/chat")[2])["messages"], [])

    def test_acao_so_da_lista_e_sem_campo_estranho(self):
        cases = {
            409: [
                {"action": "rm"},
                {"action": "tasks.submit"},
                {"action": "tasks.submit", "kind": "checksum", "path": "--apply"},
                {"action": "doctor", "command": "id"},
            ],
            400: [
                {},
                {"action": 1},
                {"action": "doctor", "../x": "1"},
                {"action": "doctor", "plan": "x"},
                {"action": "doctor", **{letter: "1" for letter in "abcdefghijklmnopqrs"}},
            ],
        }
        for expected, bodies in cases.items():
            for data in bodies:
                with self.subTest(data):
                    self.assertEqual(self.order("/api/run", data)[0], expected)
        self.assertEqual(json.loads(self.ask("GET", "/api/jobs")[2]), {"items": []})

    def test_leituras_novas(self):
        for path in (
            "/api/pulse",
            "/api/pulse?history=1",
            "/api/actions",
            "/api/chat",
            "/api/store",
            "/api/agents",
            "/api/bots",
            "/api/mesh/join",
        ):
            with self.subTest(path):
                self.assertEqual(self.ask("GET", path)[0], 200)
                self.assertEqual(self.ask("GET", path, session=False)[0], 401)
        for asked in ({"text": "--config"}, {"text": "a;id"}, {"source": "../x"}):
            query = urlencode(asked)
            self.assertEqual(self.ask("GET", f"/api/store/search?{query}")[0], 409)
        self.assertEqual(self.ask("GET", "/api/jobs?id=" + "0" * 16)[0], 409)
        self.assertEqual(self.order("/api/jobs/stop", {"id": "../x"})[0], 400)
        self.assertEqual(self.order("/api/jobs/stop", {"id": "0" * 16})[0], 409)

    def test_fundo_so_aceita_imagem(self):
        path, image = "/api/background", b"\x89PNG\r\n\x1a\n" + b"x" * 5000
        kind = {"Content-Type": "image/png"}
        kraken = (STATIC / "fundo.webp").read_bytes()
        self.assertTrue(self.ask("GET", "/fundo")[2] == kraken)
        self.assertEqual(self.post(image, path=path)[0], 415)
        self.assertEqual(self.post(b"<svg/>", {"Content-Type": "image/svg+xml"}, path=path)[0], 415)
        self.assertEqual(self.post(b"<svg/>", kind, path=path)[0], 409)
        self.assertEqual(self.post(image, {**kind, "X-Ryx-CSRF": None}, path=path)[0], 403)
        self.assertTrue(self.ask("GET", "/fundo")[2] == kraken)
        self.assertEqual(self.post(image, kind, path=path)[0], 200)
        status, headers, body = self.ask("GET", "/fundo")
        self.assertEqual((status, headers["Content-Type"], body), (200, "image/png", image))
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(self.order("/api/background/clear", {})[0], 200)
        self.assertTrue(self.ask("GET", "/fundo")[2] == kraken)


class AppTest(PanelServerCase):
    """O painel como app: ícone sem sessão, sessão que dura e convite de um uso."""

    def setUp(self):
        super().setUp()
        self.app = PanelServer(
            Service(self.ctx, {"PATH": ""}),
            session=panel_app.key(self.ctx.paths)[1],
            invited=lambda token: panel_app.redeem(self.ctx.paths, token),
        )
        thread = threading.Thread(target=self.app.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.app.server_close)
        self.addCleanup(self.app.shutdown)

    def switch(self):
        self.server, self.port = self.app, self.app.server_port
        self.cookie = f"ryx_painel_{self.port}={self.app.session}"

    def test_so_a_marca_sai_sem_sessao(self):
        for path in ("/app.webmanifest", "/icone-192.png", "/icone-512.png"):
            status, headers, body = self.ask("GET", path, session=False)
            self.assertEqual(status, 200)
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertNotIn(self.server.csrf.encode(), body)
        for path in ("/panel.js", "/api/state", "/fundo", "/app.webmanifest/../panel.js"):
            self.assertNotEqual(self.ask("GET", path, session=False)[0], 200)

    def test_convite_entra_uma_vez_e_a_sessao_dura(self):
        self.switch()
        token = panel_app.invite(self.ctx.paths).partition("token=")[2]
        status, headers, _ = self.ask("GET", f"/?token={token}", session=False)
        self.assertEqual(status, 303)
        for part in ("HttpOnly", "SameSite=Lax", "Max-Age="):
            self.assertIn(part, headers["Set-Cookie"])
        self.assertEqual(self.ask("GET", f"/?token={token}", session=False)[0], 401)
        self.assertEqual(self.ask("GET", "/api/state")[0], 200)

    def test_painel_comum_nao_aceita_convite_nem_deixa_sessao(self):
        token = panel_app.invite(self.ctx.paths).partition("token=")[2]
        self.assertEqual(self.ask("GET", f"/?token={token}", session=False)[0], 401)
        _, headers, _ = self.ask("GET", f"/?token={self.server._entry}", session=False)
        self.assertNotIn("Max-Age", headers["Set-Cookie"])


class LimitsTest(PanelServerCase):
    def head(self, *lines):
        base = [
            "POST /api/tasks/cancel HTTP/1.1",
            f"Host: 127.0.0.1:{self.port}",
            f"Origin: http://127.0.0.1:{self.port}",
            f"Cookie: {self.cookie}",
        ]
        return "\r\n".join([*base, *lines, "", ""]).encode()

    def status(self, data):
        return int(self.raw(data).split(b" ", 2)[1])

    def test_corpo_grande_e_recusado_sem_esperar_por_ele(self):
        started = time.monotonic()
        self.assertEqual(self.status(self.head("Content-Length: 999999999")), 413)
        self.assertEqual(self.status(self.head("Content-Length: 1025")), 413)
        self.assertLess(time.monotonic() - started, 3)

    def test_tamanho_ausente_ou_estranho(self):
        for lines in (
            (),
            ("Content-Length: -1",),
            ("Content-Length: abc",),
            ("Content-Length: 1", "Content-Length: 2"),
            ("Transfer-Encoding: chunked", "Content-Length: 2"),
        ):
            with self.subTest(lines):
                self.assertEqual(self.status(self.head(*lines)), 411)

    def test_pedido_malformado_nao_e_repetido_na_resposta(self):
        for data in (
            b"GET /<script> HTTP/9.9\r\n\r\n",
            b"<script>\r\n\r\n",
            b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\n\r\n",
        ):
            with self.subTest(data[:20]):
                found = self.raw(data)
                self.assertRegex(found, rb"^HTTP/1\.0 [45]\d\d ")
                self.assertNotIn(b"<script>", found)

    def test_pedido_sem_versao_e_malformado_e_nao_erro_interno(self):
        self.assertIn(b" 400 ", self.raw(b"GET /api/state\r\n\r\n").split(b"\r\n")[0])

    def test_cliente_lento_e_cortado_pelo_prazo_total(self):
        with mock.patch.object(panel, "REQUEST_TIMEOUT_S", 0.6):
            sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            self.addCleanup(sock.close)
            started = time.monotonic()
            closed = False
            while not closed and time.monotonic() - started < 5:
                try:  # um byte de cada vez, sempre dentro de um prazo por leitura
                    sock.sendall(b"G")
                    sock.settimeout(0.1)
                    closed = sock.recv(10) == b""
                except TimeoutError:
                    continue
                except ConnectionError:
                    closed = True
        self.assertTrue(closed)
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual(self.ask("GET", "/")[0], 200)

    def test_conexoes_simultaneas_tem_teto_e_a_vaga_volta(self):
        held = []
        for _ in range(panel.MAX_CONNECTIONS):
            held.append(socket.create_connection(("127.0.0.1", self.port), timeout=5))
        self.assertIn(b" 503 ", self.raw(b""))
        for sock in held:
            sock.close()
        limit = time.monotonic() + 5
        status = 503
        while status == 503 and time.monotonic() < limit:
            status = self.ask("GET", "/")[0]
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
