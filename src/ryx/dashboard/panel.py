"""Servidor do painel (ADR-0012): só em 127.0.0.1, em primeiro plano, com sessão de uso único.

Ordem de cada pedido: tamanho e prazo → Host e Origin → sessão → CSRF (em POST) → rota. O endereço
com o token vale para um acesso só; depois dele quem abre é o cookie. Nenhum pedido é registrado em
log, porque o primeiro leva o token. Erro interno vira 500 sem detalhe.
"""

from __future__ import annotations

import io
import json
import os
import re
import secrets
import socket
import socketserver
import threading
import time
from collections.abc import Callable, Mapping
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any
from urllib.parse import parse_qs, quote

from ryx.core.paths import Paths
from ryx.dashboard.panel_data import KNOWN_ERRORS, MAX_BACKGROUND_BYTES, Service, clean
from ryx.host import files
from ryx.host.services import ACTIONS, NAME_RE
from ryx.network import guests

HOST = "127.0.0.1"
REQUEST_TIMEOUT_S = 10  # para o pedido inteiro chegar, não por leitura
WRITE_TIMEOUT_S = 10
MAX_BODY_BYTES = 1024
MAX_BODIES = {  # o resto fica em MAX_BODY_BYTES
    "/api/run": 24 * 1024,
    "/api/chat/send": 32 * 1024,
    "/api/accounts/connect": 4 * 1024,
    "/api/background": MAX_BACKGROUND_BYTES,
    "/api/files/save": 3 * 1024 * 1024,  # 512 KB de texto, com folga para o escape do JSON
    "/api/files/make": 8 * 1024,
    "/api/files/move": 16 * 1024,
    "/api/files/trash": 8 * 1024,
}
UPLOAD, DOWNLOAD = "/api/files/upload", "/baixar"
IDLE_S = 30  # envio e download podem demorar; ficar parado, não
MAX_TRANSFERS = 3
MAX_FIELDS = 16  # os de uma ação
MAX_CONNECTIONS = 16
TASK_ID_RE = re.compile(r"[0-9a-f]{12}")
PORT_RE = re.compile(r"[1-9][0-9]{0,4}")
# Mexem em quem pode entrar neste aparelho.
ONLY_HERE = ("node.init", "node.grant", "node.deny", "node.revoke", "node.card", "app.logout")
PLAN_RE = re.compile(r"[0-9a-f]{64}")
JOB_RE = re.compile(r"[0-9a-f]{16}")
FIELD_RE = re.compile(r"[a-z]{1,20}")
ACTION_PATHS = (
    "/api/tasks/cancel",
    "/api/server/action",
    "/api/run",
    "/api/jobs/stop",
    "/api/chat/send",
    "/api/chat/clear",
    "/api/background",
    "/api/background/clear",
    "/api/accounts/connect",
    "/api/accounts/login",
    "/api/bots/connect",
    "/api/mesh/invite",
    "/api/mesh/answer",
    "/api/mesh/enter",
    "/api/mesh/scan",
    "/api/files/save",
    "/api/files/make",
    "/api/files/move",
    "/api/files/trash",
    "/api/files/restore",
    UPLOAD,
)
READ_PATHS = (
    "/api/state",
    "/api/pulse",
    "/api/actions",
    "/api/jobs",
    "/api/chat",
    "/api/commands",
    "/api/server/log",
    "/api/store",
    "/api/store/search",
    "/api/store/info",
    "/api/store/updates",
    "/api/agents",
    "/api/bots",
    "/api/mesh/join",
    "/api/accounts",
    "/api/files",
    "/api/files/list",
    "/api/files/read",
    "/api/projects",
    "/api/projects/search",
    "/api/history",
    "/fundo",
    DOWNLOAD,
)
CSRF_HEADER = "X-Ryx-CSRF"
APP_AGENT = "KrakenApp/"  # o app Android se apresenta assim; muda só a tela, não a permissão
LOGIN_BACK = "/entrar"  # para onde o provedor de IA devolve a pessoa
IMAGE_KINDS = ("image/webp", "image/png", "image/jpeg")
HOME = "/painel"  # onde o ícone abre. Com a raiz, ele pegaria todo endereço deste aparelho
ASSETS = {
    "/": ("panel.html", "text/html; charset=utf-8"),
    HOME: ("panel.html", "text/html; charset=utf-8"),
    "/panel.css": ("panel.css", "text/css; charset=utf-8"),
    "/panel.js": ("panel.js", "text/javascript; charset=utf-8"),
    "/panel-store.js": ("panel-store.js", "text/javascript; charset=utf-8"),
    "/panel-mesh.js": ("panel-mesh.js", "text/javascript; charset=utf-8"),
    "/panel-hub.js": ("panel-hub.js", "text/javascript; charset=utf-8"),
}
# Só a marca, sem dado nenhum: o Android busca estes sem o cookie ao instalar o app.
PUBLIC = {
    "/app.webmanifest": ("app.webmanifest", "application/manifest+json"),
    "/icone-192.png": ("icone-192.png", "image/png"),
    "/icone-512.png": ("icone-512.png", "image/png"),
}
YEAR_S = 365 * 24 * 3600
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; "
        "frame-ancestors 'none'; "
        "require-trusted-types-for 'script'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}
BUSY = b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"


def same(given: str, expected: str) -> bool:
    """Compara em tempo constante; aceita qualquer texto que venha do pedido."""
    return secrets.compare_digest(given.encode("utf-8", "replace"), expected.encode("utf-8"))


def load_assets() -> dict[str, tuple[bytes, str]]:
    """Lê os arquivos do próprio pacote, na partida: cópia mexida em outra pasta não entra."""
    folder = resources.files("ryx").joinpath("static")
    return {
        path: (folder.joinpath(name).read_bytes(), kind)
        for path, (name, kind) in {**ASSETS, **PUBLIC}.items()
    }


class Refused(Exception):
    """Pedido recusado. O texto vai para quem pediu, então não traz detalhe interno."""

    def __init__(self, status: HTTPStatus, text: str) -> None:
        super().__init__(text)
        self.status = status


class _DeadlineReader(io.RawIOBase):
    """Lê do socket até um prazo total: cliente que manda um byte por vez não segura a thread."""

    def __init__(self, sock: socket.socket, seconds: float) -> None:
        self._sock = sock
        self._deadline = time.monotonic() + seconds

    def extend(self, seconds: float) -> None:
        self._deadline = time.monotonic() + seconds

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        self._sock.settimeout(left)
        return self._sock.recv_into(buffer)


class PanelServer(ThreadingHTTPServer):
    daemon_threads = True
    # No Windows, reusar o endereço deixaria outro programa escutar na mesma porta.
    allow_reuse_address = os.name != "nt"
    request_queue_size = MAX_CONNECTIONS

    def __init__(
        self,
        service: Service,
        port: int = 0,
        host: str = HOST,
        session: str | None = None,
        invited: Callable[[str], bool] | None = None,
        visits: Paths | None = None,
    ) -> None:
        """`session` é a do app: vale entre uma partida e outra, e `invited` confere o convite.

        `visits` liga a entrada de outro aparelho (ADR-0034), com sessão à parte em `guests`.
        """
        if host != HOST:
            raise ValueError(f"o painel só escuta em {HOST}")
        self.service = service
        self.assets = load_assets()
        self.lasting = session is not None
        self.session = session or secrets.token_urlsafe(32)
        self._invited = invited
        self.visits = visits
        self.csrf = secrets.token_urlsafe(32)
        self._entry: str | None = secrets.token_urlsafe(32)
        self._entry_lock = threading.Lock()
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self.transfers = threading.BoundedSemaphore(MAX_TRANSFERS)
        super().__init__((host, port), PanelHandler)
        self.authority = f"{HOST}:{self.server_port}"
        self.origin = f"http://{self.authority}"
        self.entry_url = f"{self.origin}/?token={self._entry}"

    def server_bind(self) -> None:
        """Como o HTTPServer, mas sem perguntar o nome da máquina ao DNS."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def server_close(self) -> None:
        super().server_close()
        self.service.close()

    def use_entry(self, token: str) -> bool:
        with self._entry_lock:
            if self._entry is not None and same(token, self._entry):
                self._entry = None
                return True
            return self._invited is not None and self._invited(token)

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._slots.acquire(blocking=False):
            try:
                request.settimeout(1)
                request.sendall(BUSY)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Conexão que caiu no meio não é defeito do painel, e o traceback não vai para a tela."""


class PanelHandler(BaseHTTPRequestHandler):
    server: PanelServer
    default_request_version = "HTTP/1.0"

    def setup(self) -> None:
        super().setup()
        self._source = _DeadlineReader(self.connection, REQUEST_TIMEOUT_S)
        self.rfile = io.BufferedReader(self._source)

    def version_string(self) -> str:
        return "ryx"

    def log_message(self, format: str, *args: Any) -> None:
        """Sem registro: a linha do primeiro pedido leva o token."""

    # ---- respostas -----------------------------------------------------------------------------

    def _send(
        self, status: int, body: bytes, kind: str, extra: Mapping[str, str] | None = None
    ) -> None:
        self.connection.settimeout(WRITE_TIMEOUT_S)
        self.send_response(status)
        for name, value in {**SECURITY_HEADERS, **(extra or {})}.items():
            self.send_header(name, value)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(
        self, status: int, data: Mapping[str, Any], extra: Mapping[str, str] | None = None
    ) -> None:
        body = json.dumps(data, ensure_ascii=True).encode("ascii")
        self._send(status, body, "application/json; charset=utf-8", extra)

    def _refuse(self, status: HTTPStatus, text: str) -> None:
        extra = {"Allow": "GET, POST"} if status == HTTPStatus.METHOD_NOT_ALLOWED else None
        if getattr(self, "path", "").startswith("/api/"):
            self._json(status, {"error": text}, extra)
        else:
            self._send(status, (text + "\n").encode("utf-8"), "text/plain; charset=utf-8", extra)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Erros da biblioteca (pedido malformado, método sem suporte) sem repetir o pedido."""
        self.close_connection = True
        if code == HTTPStatus.NOT_IMPLEMENTED:
            self._refuse(HTTPStatus.METHOD_NOT_ALLOWED, "método não aceito")
        else:
            self._refuse(HTTPStatus(code), "pedido inválido")

    # ---- conferências --------------------------------------------------------------------------

    def _size(self, limit: int) -> int:
        if self.headers.get("Transfer-Encoding") is not None:
            raise Refused(HTTPStatus.LENGTH_REQUIRED, "informe o tamanho do corpo")
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,18}", sizes[0]):
            raise Refused(HTTPStatus.LENGTH_REQUIRED, "informe o tamanho do corpo")
        if int(sizes[0]) > limit:
            raise Refused(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "corpo grande demais")
        return int(sizes[0])

    def _body(self) -> bytes:
        return self.rfile.read(self._size(MAX_BODIES.get(self.path, MAX_BODY_BYTES)))

    def _check_source(self, writing: bool) -> None:
        """Host contra DNS rebinding; Origin e Sec-Fetch-Site contra página de outra origem."""
        if len(self.requestline.split()) != 3:  # HTTP/0.9: não tem cabeçalho a conferir
            raise Refused(HTTPStatus.BAD_REQUEST, "pedido inválido")
        self._port = self._door(HOST)
        origins = self.headers.get_all("Origin", [])
        if origins != [f"http://{HOST}:{self._port}"] and (origins or writing):
            raise Refused(HTTPStatus.FORBIDDEN, "origem não aceita")
        site = self.headers.get("Sec-Fetch-Site", "none")
        private = self.path.startswith(("/api/", DOWNLOAD))
        if private and site not in ("same-origin", "none"):
            raise Refused(HTTPStatus.FORBIDDEN, "origem não aceita")

    def _door(self, *names: str) -> int:
        """A porta por onde o pedido veio: a daqui, ou a do túnel de um par convidado."""
        given = self.headers.get_all("Host", [])
        name, _, port = given[0].partition(":") if len(given) == 1 else ("", "", "")
        if name in names and PORT_RE.fullmatch(port):
            if int(port) == self.server.server_port:
                return int(port)
            if self.server.visits is not None and guests.knows(self.server.visits, int(port)):
                return int(port)
        raise Refused(HTTPStatus.FORBIDDEN, "endereço não aceito")

    @property
    def _visiting(self) -> bool:
        return self._port != self.server.server_port

    @property
    def _cookie_name(self) -> str:
        return f"ryx_painel_{self._port}"

    def _good(self, value: str) -> bool:
        if not self._visiting:
            return same(value, self.server.session)
        self.visitor = guests.who(self.server.visits, value, self._port)
        return self.visitor is not None

    def _has_session(self) -> bool:
        for part in ";".join(self.headers.get_all("Cookie", [])).split(";"):
            name, _, value = part.strip().partition("=")
            if name == self._cookie_name and self._good(value):
                return True
        return False

    def _check_session(self) -> None:
        if not self._has_session():
            if self._visiting:
                text = "Entrada encerrada. Abra de novo pelo Kraken do computador."
                raise Refused(HTTPStatus.UNAUTHORIZED, text)
            how = "ryx app open" if self.server.lasting else "ryx panel"
            text = f"Sessão inválida ou encerrada. Rode {how} no Termux e abra o endereço novo."
            raise Refused(HTTPStatus.UNAUTHORIZED, text)

    # ---- rotas ---------------------------------------------------------------------------------

    def do_GET(self) -> None:
        self._answer(self._get)

    def do_POST(self) -> None:
        self._answer(self._post)

    def _answer(self, route: Any) -> None:
        try:
            route()
        except Refused as exc:
            self._refuse(exc.status, str(exc))
        except (TimeoutError, ConnectionError):
            self.close_connection = True
        except Exception as exc:
            self.server.service.ctx.logger.error("painel: erro interno (%s)", type(exc).__name__)
            self._refuse(HTTPStatus.INTERNAL_SERVER_ERROR, "erro interno do painel")

    def _login_back(self, query: str) -> None:
        """A volta do login direto. Vem de outro site e por `localhost`, o nome que o provedor
        aceita, então não há cookie aqui: quem prova o pedido é o `state`, que vale uma vez."""
        self._port = self._door("localhost", HOST)
        state, code = self._param(query, "state"), self._param(query, "code")
        if not state or not code:  # cancelou lá: o login continua aberto para tentar de novo
            raise Refused(HTTPStatus.BAD_REQUEST, "o site não mandou o código; entre de novo")
        try:
            app = self.server.service.accounts_finish(state, code, self._param(query, "iss"))
        except KNOWN_ERRORS as exc:
            raise Refused(HTTPStatus.CONFLICT, clean(str(exc))) from exc
        if app:  # o navegador não tem a sessão do app: mandar para o painel daria em recusa
            done = b"Conta ligada. Pode voltar para o app Kraken."
            self._send(HTTPStatus.OK, done, "text/plain; charset=utf-8")
            return
        where = {"Location": f"http://{HOST}:{self._port}{HOME}#contas"}
        self._send(HTTPStatus.SEE_OTHER, b"", "text/plain; charset=utf-8", where)

    def _get(self) -> None:
        path, _, query = self.path.partition("?")
        if path == LOGIN_BACK and len(self.requestline.split()) == 3:
            self._login_back(query)
            return
        self._check_source(writing=False)
        if path == "/" and query:
            self._enter(query)
            return
        if path in PUBLIC:
            self._send(HTTPStatus.OK, *self.server.assets[path])
            return
        self._check_session()
        if path in self.server.assets:
            self._send(HTTPStatus.OK, *self.server.assets[path])
        elif path == "/api/state":
            found = {**self.server.service.snapshot(), "csrf": self.server.csrf}
            self._json(HTTPStatus.OK, {**found, "visiting": self._visiting})
        elif path == "/fundo":
            image = self.server.service.background()
            if image is None:
                raise Refused(HTTPStatus.NOT_FOUND, "sem imagem de fundo")
            self._send(HTTPStatus.OK, *image)
        elif path == DOWNLOAD:
            self._download(query)
        elif path in READ_PATHS:
            self._refuse_visitor(path)  # o convite aberto na tela do celular fica nela
            try:
                self._json(HTTPStatus.OK, self._lookup(path, query))
            except KNOWN_ERRORS as exc:
                raise Refused(HTTPStatus.CONFLICT, clean(str(exc))) from exc
        elif path in ACTION_PATHS:
            raise Refused(HTTPStatus.METHOD_NOT_ALLOWED, "método não aceito")
        else:
            raise Refused(HTTPStatus.NOT_FOUND, "não existe")

    def _lookup(self, path: str, query: str) -> Mapping[str, Any]:
        service = self.server.service
        if path == "/api/server/log":
            return service.service_log(self._param(query, "name"))
        if path == "/api/jobs":
            job = self._param(query, "id")
            return service.job(job) if job else service.job_list()
        if path == "/api/store/search":
            asked = ("text", "source", "subject", "page")
            return service.store_search(*(self._param(query, name) for name in asked))
        if path == "/api/projects/search":
            return service.repo_search(self._param(query, "text"))
        if path == "/api/store/info":
            return service.store_info(self._param(query, "name"))
        if path == "/api/pulse":
            found = service.pulse()
            return {**found, "history": service.history()} if query == "history=1" else found
        if path in ("/api/files/list", "/api/files/read"):
            work = service.files_list if path.endswith("list") else service.files_read
            return work(self._param(query, "shelf"), self._param(query, "path"))
        reads = {
            "/api/files": service.files_state,
            "/api/projects": service.projects_state,
            "/api/history": service.measures,
            "/api/commands": service.commands,
            "/api/actions": service.actions,
            "/api/chat": service.conversation,
            "/api/store": service.store_state,
            "/api/store/updates": service.store_updates,
            "/api/agents": service.agents_state,
            "/api/bots": service.bots_state,
            "/api/mesh/join": service.mesh_join,
            "/api/accounts": service.accounts_state,
        }
        return reads[path]()

    @staticmethod
    def _param(query: str, name: str) -> str:
        try:
            return parse_qs(query, max_num_fields=4).get(name, [""])[0]
        except ValueError:
            return ""

    def _enter(self, query: str) -> None:
        """Troca o token do endereço, que vale uma vez, pelo cookie, e limpa o endereço."""
        token = self._param(query, "token")
        extra = {"Location": HOME}
        if self._visiting:
            session = guests.redeem(self.server.visits, token, self._port)
            if session is None:
                self._check_session()
            else:
                cookie = f"{self._cookie_name}={session}; Path=/; HttpOnly; SameSite=Lax"
                extra["Set-Cookie"] = cookie
        elif self.server.use_entry(token):
            value = f"{self._cookie_name}={self.server.session}"
            age = f"; Max-Age={YEAR_S}" if self.server.lasting else ""
            # Lax, e não Strict: no Android o Chrome trata o endereço aberto por outro app (o Termux
            # ou o ícone) como vindo de fora, e com Strict a página abria sem sessão. O que lê ou
            # grava confere a origem em `_check_source`, sem depender do cookie.
            extra["Set-Cookie"] = f"{value}; Path=/; HttpOnly; SameSite=Lax{age}"
        else:
            self._check_session()
        self._send(HTTPStatus.SEE_OTHER, b"", "text/plain; charset=utf-8", extra)

    def _check_order(self) -> None:
        self._check_source(writing=True)
        self._check_session()
        if not same(self.headers.get(CSRF_HEADER, ""), self.server.csrf):
            raise Refused(HTTPStatus.FORBIDDEN, "pedido sem a prova desta sessão")

    def _transfer(self) -> Any:
        if not self.server.transfers.acquire(blocking=False):
            raise Refused(HTTPStatus.SERVICE_UNAVAILABLE, "já há envio demais; espere um terminar")
        return self.server.transfers

    def _upload(self, query: str) -> None:
        """O corpo é o arquivo. Vai aos pedaços para o disco: nunca inteiro na memória."""
        self._check_order()
        if self.headers.get("Content-Type", "") != "application/octet-stream":
            raise Refused(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "envie o arquivo sem formato")
        size = self._size(files.MAX_UPLOAD_BYTES)

        def read(count: int) -> bytes:
            self._source.extend(IDLE_S)
            return self.rfile.read1(count)

        slot = self._transfer()
        try:
            shelf, path = self._param(query, "shelf"), self._param(query, "path")
            self._json(HTTPStatus.OK, self.server.service.files_receive(shelf, path, size, read))
        except KNOWN_ERRORS as exc:
            raise Refused(HTTPStatus.CONFLICT, clean(str(exc))) from exc
        finally:
            slot.release()

    def _download(self, query: str) -> None:
        slot = self._transfer()
        try:
            shelf, path = self._param(query, "shelf"), self._param(query, "path")
            try:
                handle, size, name = self.server.service.files_open(shelf, path)
            except KNOWN_ERRORS as exc:
                raise Refused(HTTPStatus.CONFLICT, clean(str(exc))) from exc
            with handle:
                self.connection.settimeout(IDLE_S)
                self.send_response(HTTPStatus.OK)
                for key, value in SECURITY_HEADERS.items():
                    self.send_header(key, value)
                # Sempre baixa, nunca abre: uma página guardada aqui rodaria com esta sessão.
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                named = f"attachment; filename*=UTF-8''{quote(name, safe='')}"
                self.send_header("Content-Disposition", named)
                self.end_headers()
                left = size
                while left and (part := handle.read(min(files.CHUNK, left))):
                    self.wfile.write(part)
                    left -= len(part)
                self.close_connection = True
        finally:
            slot.release()

    def _post(self) -> None:
        path, _, query = self.path.partition("?")
        if path == UPLOAD:
            self._upload(query)
            return
        body = self._body()
        self._check_order()
        if self.path not in ACTION_PATHS:
            known = self.path in (*self.server.assets, *READ_PATHS)
            status = HTTPStatus.METHOD_NOT_ALLOWED if known else HTTPStatus.NOT_FOUND
            raise Refused(status, "método não aceito" if known else "não existe")
        kinds = ("application/json",) if self.path != "/api/background" else IMAGE_KINDS
        if self.headers.get("Content-Type", "") not in kinds:
            wanted = "envie JSON" if len(kinds) == 1 else "envie uma imagem"
            raise Refused(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, wanted)
        try:
            self._json(HTTPStatus.OK, self._act(body))
        except KNOWN_ERRORS as exc:
            raise Refused(HTTPStatus.CONFLICT, clean(str(exc))) from exc

    def _refuse_visitor(self, path: str, action: str = "") -> None:
        """Quem manda de longe não decide quem mais entra: isso é na tela deste celular."""
        if self._visiting and (path.startswith("/api/mesh/") or action in ONLY_HERE):
            raise Refused(HTTPStatus.FORBIDDEN, "isso só se faz na tela do próprio celular")

    def _act(self, body: bytes) -> Mapping[str, Any]:
        service, path = self.server.service, self.path
        self._refuse_visitor(path)
        if path == "/api/tasks/cancel":
            data = self._read(body, "id")
            if not TASK_ID_RE.fullmatch(data["id"]):
                raise Refused(HTTPStatus.BAD_REQUEST, "id de tarefa inválido")
            return service.cancel(data["id"], data.get("plan"))
        if path == "/api/server/action":
            data = self._read(body, "name", "action")
            if not NAME_RE.fullmatch(data["name"]) or data["action"] not in ACTIONS:
                raise Refused(HTTPStatus.BAD_REQUEST, "serviço ou ação inválidos")
            return service.service_action(data["name"], data["action"], data.get("plan"))
        if path == "/api/run":
            data = self._read(body, "action", more=True)
            fields = {k: v for k, v in data.items() if k not in ("action", "plan")}
            self._refuse_visitor(path, data["action"])
            return service.run_action(data["action"], fields, data.get("plan"))
        if path == "/api/jobs/stop":
            data = self._read(body, "id")
            if not JOB_RE.fullmatch(data["id"]):
                raise Refused(HTTPStatus.BAD_REQUEST, "ação inválida")
            service.jobs.stop(data["id"])
            return service.job(data["id"])
        if path == "/api/chat/send":
            data = self._read(body, "adapter", "text", "share", "heavy")
            return service.ask(
                data["adapter"], data["text"], data["share"] == "yes", data["heavy"] == "yes"
            )
        if path == "/api/accounts/connect":
            data = self._read(body, "provider", "name", "url", "key", "model")
            return service.accounts_connect(
                data["provider"], data["name"], data["url"], data["key"], data["model"]
            )
        if path == "/api/accounts/login":
            data = self._read(body, "provider", "name")
            callback = f"http://localhost:{self._port}{LOGIN_BACK}"
            app = APP_AGENT in self.headers.get("User-Agent", "")
            return service.accounts_login(data["provider"], data["name"], callback, app)
        if path == "/api/bots/connect":
            data = self._read(body, "name", "token")
            return service.bots_connect(data["name"], data["token"])
        if path == "/api/mesh/answer":
            return service.mesh_answer(self._read(body, "answer")["answer"])
        if path == "/api/mesh/enter":
            return service.mesh_enter(self._read(body, "code")["code"][:60])
        if path == "/api/mesh/scan":
            return service.mesh_scan(self._read(body, "code")["code"][:60])
        if path == "/api/files/save":
            data = self._read(body, "shelf", "path", "text", "base")
            return service.files_save(data["shelf"], data["path"], data["text"], data["base"])
        if path == "/api/files/move":
            data = self._read(body, "shelf", "path", "target")
            return service.files_move(data["shelf"], data["path"], data["target"])
        if path == "/api/files/restore":
            data = self._read(body, "shelf", "id")
            return service.files_restore(data["shelf"], data["id"])
        if path in ("/api/files/make", "/api/files/trash"):
            data = self._read(body, "shelf", "path")
            work = service.files_make if path.endswith("make") else service.files_trash
            return work(data["shelf"], data["path"])
        if path == "/api/background":
            service.set_background(body)
            return {"done": True}
        self._read(body)
        if path == "/api/mesh/invite":
            return service.mesh_invite()
        if path == "/api/chat/clear":
            service.chat.clear()
            return service.conversation()
        service.clear_background()
        return {"done": True}

    @staticmethod
    def _read(body: bytes, *names: str, more: bool = False) -> dict[str, str]:
        """Objeto só com estes campos, todos texto, e `plan` se vier. `more` aceita os da ação."""
        try:
            data = json.loads(body)
        except (ValueError, RecursionError) as exc:
            raise Refused(HTTPStatus.BAD_REQUEST, "JSON inválido") from exc
        if not isinstance(data, dict) or not set(names) <= set(data):
            raise Refused(HTTPStatus.BAD_REQUEST, "campos inválidos")
        extra = set(data) - {*names, "plan"}
        if extra and not (
            more and len(extra) <= MAX_FIELDS and all(map(FIELD_RE.fullmatch, extra))
        ):
            raise Refused(HTTPStatus.BAD_REQUEST, "campos inválidos")
        if not all(isinstance(value, str) for value in data.values()):
            raise Refused(HTTPStatus.BAD_REQUEST, "campos inválidos")
        if "plan" in data and not PLAN_RE.fullmatch(data["plan"]):
            raise Refused(HTTPStatus.BAD_REQUEST, "plano inválido")
        return data
