"""Lê uma página pública para um agente, como texto (ADR-0022).

O endereço é escolhido pela pessoa ao criar o agente, nunca pelo modelo. Mesmo assim o site do outro
lado não é confiável, então:

- só HTTPS, porta 443, sem senha no endereço;
- o nome é resolvido aqui e a conexão vai ao IP conferido: nome que aponta para a rede de casa, para
  o próprio aparelho ou para outro endereço reservado é recusado, também depois de redirecionar;
- tamanho, prazo e número de redirecionamentos têm teto;
- sai só texto: nenhum script, imagem ou arquivo é aberto.
"""

from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import time
from collections.abc import Callable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ryx.core.outcome import UserError

URL_RE = re.compile(r"https://[^\s\x00-\x1f\x7f\"'<>\\^`{|}]{1,500}")
MAX_BYTES = 512 * 1024
MAX_REDIRECTS = 3
DEADLINE_S = 20.0
KINDS = ("text/html", "application/xhtml+xml", "text/plain", "text/markdown", "application/json",
         "application/xml", "text/xml", "application/rss+xml", "application/atom+xml")  # fmt: skip
HIDDEN = frozenset({"script", "style", "noscript", "template", "svg", "iframe", "object"})
BLOCKS = frozenset({"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "article",
                    "section", "title", "item", "entry", "description", "summary", "table",
                    "ul", "ol", "header", "footer", "pubdate", "updated"})  # fmt: skip

Resolve = Callable[[str, int], list[str]]


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def check_url(url: str) -> str:
    """Só a forma. Quem confere para onde o nome aponta é `fetch`, na hora."""
    parts = urlsplit(url) if URL_RE.fullmatch(url) else None
    try:
        good = (
            parts is not None
            and parts.hostname is not None
            and "." in parts.hostname
            and parts.port in (None, 443)
            and parts.username is None
            and parts.password is None
            and (not _is_ip(parts.hostname) or public(parts.hostname))
        )
    except ValueError:
        good = False
    if not good:
        raise UserError("página inválida: use um endereço público, como https://exemplo.com/feed")
    return url


def resolve(host: str, port: int) -> list[str]:
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(item[4][0]) for item in found))


def public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return False
    inner = getattr(ip, "ipv4_mapped", None) or getattr(ip, "sixtofour", None)
    if inner is not None:
        return public(str(inner))
    return ip.is_global and not ip.is_multicast


class _Pinned(http.client.HTTPSConnection):
    """Conecta no IP já conferido e valida o certificado pelo nome."""

    def __init__(self, host: str, address: str, timeout: float) -> None:
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self._address = address
        self._tls = ssl.create_default_context()

    def connect(self) -> None:
        plain = socket.create_connection((self._address, 443), self.timeout)
        try:
            self.sock = self._tls.wrap_socket(plain, server_hostname=self.host)
        except BaseException:
            plain.close()
            raise


def _read(response: http.client.HTTPResponse, connection: http.client.HTTPConnection,
          deadline: float) -> bytes:  # fmt: skip
    raw = b""
    while len(raw) <= MAX_BYTES:
        left = deadline - time.monotonic()
        if left <= 0:
            raise UserError("a página demorou demais")
        if connection.sock is not None:
            connection.sock.settimeout(left)
        chunk = response.read1(64 * 1024)
        if not chunk:
            break
        raw += chunk
    return raw[:MAX_BYTES]


class _Text(HTMLParser):
    """Só o texto visível. Serve também para RSS e Atom: nada de interpretador de XML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in HIDDEN:
            self._hidden += 1
        elif tag in BLOCKS:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in HIDDEN:
            self._hidden = max(0, self._hidden - 1)
        elif tag in BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)

    def set_cdata_mode(self, elem: str, **kwargs: bool) -> None:
        if elem in ("script", "style"):  # em RSS o título também tem marcação dentro
            super().set_cdata_mode(elem, **kwargs)


def to_text(raw: bytes, kind: str, charset: str | None) -> str:
    try:
        text = raw.decode(charset or "utf-8", "replace")
    except LookupError:
        text = raw.decode("utf-8", "replace")
    if kind.startswith("text/plain") or kind in ("text/markdown", "application/json"):
        plain = text
    else:
        # `<![CDATA[ ... ]]>` é comum em RSS e traz HTML dentro: vira marcação normal.
        text = text.replace("<![CDATA[", " ").replace("]]>", " ")
        parser = _Text()
        parser.feed(text)
        parser.close()
        plain = "".join(parser.parts)
    lines = (" ".join(line.split()) for line in plain.splitlines())
    return "\n".join(line for line in lines if line)


def fetch(
    url: str,
    resolver: Resolve = resolve,
    connect: Callable[[str, str, float], http.client.HTTPConnection] = _Pinned,
    timeout_s: float = DEADLINE_S,
) -> str:
    deadline = time.monotonic() + timeout_s
    for _ in range(MAX_REDIRECTS + 1):
        check_url(url)
        parts = urlsplit(url)
        host = parts.hostname or ""
        try:
            found = resolver(host.encode("idna").decode("ascii"), 443)
        except (OSError, UnicodeError):
            raise UserError(f"não achei o site {host[:80]}") from None
        if not found or not all(map(public, found)):
            raise UserError(f"{host[:80]} aponta para um endereço que não é público")
        left = max(0.1, deadline - time.monotonic())
        connection = connect(host, found[0], left)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        headers = {"User-Agent": "Mozilla/5.0 (compatible; ryx)", "Accept-Encoding": "identity",
                   "Accept": "text/html,application/rss+xml,application/xml,text/plain,*/*;q=0.1",
                   "Connection": "close"}  # fmt: skip
        try:
            connection.request("GET", target.encode("ascii", "ignore").decode(), headers=headers)
            response = connection.getresponse()
            where = response.getheader("Location")
            if response.status in (301, 302, 303, 307, 308) and where:
                url = urljoin(url, where).partition("#")[0]
                continue
            if response.status != http.client.OK:
                raise UserError(f"a página respondeu HTTP {response.status}")
            kind = response.headers.get_content_type()
            if kind not in KINDS:
                raise UserError("isso não é uma página de texto")
            raw = _read(response, connection, deadline)
            return to_text(raw, kind, response.headers.get_content_charset())
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise UserError(f"não consegui abrir a página ({type(exc).__name__})") from None
        finally:
            connection.close()
    raise UserError("a página redireciona demais")
