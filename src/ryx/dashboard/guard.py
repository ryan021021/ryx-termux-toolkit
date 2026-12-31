"""O porteiro do painel: confere tamanho, origem, endereço e sessão antes de qualquer rota."""

from __future__ import annotations

import io
import json
import re
import secrets
import socket
import time
from collections.abc import Mapping
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Any

from ryx.dashboard.service.wallpaper import MAX_BACKGROUND_BYTES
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
PORT_RE = re.compile(r"[1-9][0-9]{0,4}")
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


def same(given: str, expected: str) -> bool:
    """Compara em tempo constante; aceita qualquer texto que venha do pedido."""
    return secrets.compare_digest(given.encode("utf-8", "replace"), expected.encode("utf-8"))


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


class Guarded(BaseHTTPRequestHandler):
    server: Any  # o `PanelServer` de `panel.py`
    default_request_version = "HTTP/1.0"

    def setup(self) -> None:
        super().setup()
        self._source = _DeadlineReader(self.connection, REQUEST_TIMEOUT_S)
        self.rfile = io.BufferedReader(self._source)

    def version_string(self) -> str:
        return "ryx"

    def log_message(self, format: str, *args: Any) -> None:
        """Sem registro: a linha do primeiro pedido leva o token."""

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
