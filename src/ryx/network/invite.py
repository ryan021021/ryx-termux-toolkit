"""Entrar na rede por código (ADR-0033): um celular mostra, o outro digita, a pessoa aprova.

O código vale uma vez e por cinco minutos. Ele traz o endereço e um segredo sorteado de 64 bits; os
dois cartões vão com HMAC-SHA256 desse segredo, então quem está na mesma rede não troca a chave no
caminho nem entra sem ter visto a tela. O cartão não tem segredo nenhum. Depois disso tudo continua
pelo OpenSSH, com a chave de cada um (ADR-0004), e quem entra não ganha permissão nenhuma.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import selectors
import socket
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from ryx.network import fleet, pairing
from ryx.network.errors import MeshError

WINDOW_S = 300
AFTER_S = 60  # depois do sim, o tempo para o outro buscar a resposta
WAIT_S = 5.0  # uma conexão que não fala não segura a porta
MAX_LINE = 6 * 1024
MAX_WRONG = 30
POLL_S = 1.5
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # sem I, L, O e U, que se confundem
CODE_BYTES = 15  # 4 do endereço, 2 da porta, 8 do segredo, 1 de conferência
NONCE_RE = re.compile(r"[0-9a-f]{32}")
MAC_RE = re.compile(r"[0-9a-f]{64}")

WAITING, ASKED, ACCEPTED, DENIED, CLOSED = "WAITING", "ASKED", "ACCEPTED", "DENIED", "CLOSED"
PREFIX = "KRAKEN:"  # o que o QR leva antes do código
SWEEP_S = 1.0
REFUSED = "REFUSED"  # o código está certo, mas o cartão não serve aqui


class Answered(MeshError):
    """Quem respondeu provou que tem o código, e a resposta foi não."""


def _check(data: bytes) -> int:
    return hashlib.sha256(b"ryx-convite" + data).digest()[0]


def make_code(host: str, port: int, secret: bytes) -> str:
    data = ipaddress.IPv4Address(host).packed + port.to_bytes(2, "big") + secret
    number = int.from_bytes(data + bytes([_check(data)]), "big")
    text = "".join(ALPHABET[number >> shift & 31] for shift in range(115, -1, -5))
    return "-".join(text[at : at + 4] for at in range(0, 24, 4))


def read_code(typed: str, loopback: bool = False) -> tuple[str, int, bytes]:
    typed = typed.strip().upper().removeprefix(PREFIX)
    text = re.sub(r"[\s-]", "", typed).translate(str.maketrans("OIL", "011"))
    if len(text) != 24 or set(text) - set(ALPHABET):
        raise MeshError("o código tem 24 letras e números; confira na tela do outro aparelho")
    number = 0
    for char in text:
        number = number << 5 | ALPHABET.index(char)
    data = number.to_bytes(CODE_BYTES, "big")
    if _check(data[:-1]) != data[-1]:
        raise MeshError("código com alguma letra trocada; confira na tela do outro aparelho")
    host, port = ipaddress.IPv4Address(data[:4]), int.from_bytes(data[4:6], "big")
    if port < 1024 or not (pairing.nearby(str(host)) or (loopback and host.is_loopback)):
        raise MeshError("esse código aponta para fora da sua rede; não entro")
    return str(host), port, data[6:14]


def _seal(secret: bytes, *parts: str) -> str:
    text = "\n".join(("ryx-convite-1", *parts)).encode()
    return hmac.new(secret, text, hashlib.sha256).hexdigest()


def _same(good: str, given: object) -> bool:
    known = isinstance(given, str) and MAC_RE.fullmatch(given)
    return bool(known) and hmac.compare_digest(good, str(given))


def _read_line(sock: socket.socket) -> dict[str, Any]:
    data, end = b"", time.monotonic() + WAIT_S
    while not data.endswith(b"\n"):
        left = end - time.monotonic()
        if left <= 0 or len(data) > MAX_LINE:
            raise MeshError("mensagem grande ou lenta demais")
        sock.settimeout(left)
        chunk = sock.recv(MAX_LINE + 1 - len(data))
        if not chunk:
            raise MeshError("a conexão fechou no meio")
        data += chunk
    try:
        found = json.loads(data)
    except (ValueError, RecursionError) as exc:
        raise MeshError("mensagem estragada") from exc
    if not isinstance(found, dict):
        raise MeshError("mensagem estragada")
    return found


class Invite:
    """O lado que mostra o código. Escuta só no endereço da rede e só enquanto o convite vale."""

    def __init__(
        self,
        card: str,
        host: str,
        accept: Callable[[dict[str, Any]], None],
        check: Callable[[dict[str, Any]], None] = lambda _found: None,
        window_s: float = WINDOW_S,
        clock: Callable[[], float] = time.monotonic,
        secret: bytes | None = None,
        port: int = 0,
    ) -> None:
        """`secret` e `port` vêm do QR do computador; sem eles, são sorteados aqui."""
        self._card, self._accept, self._check, self._clock = card, accept, check, clock
        self._secret = secret or secrets.token_bytes(8)
        self._lock = threading.Lock()
        self._sock = socket.create_server((host, port), backlog=4)
        self._sock.settimeout(0.5)
        self.code = make_code(host, self._sock.getsockname()[1], self._secret)
        self.state, self.detail = WAITING, ""
        self.guest: dict[str, Any] | None = None
        self.heard = threading.Event()  # o outro já buscou a resposta
        self._wrong = 0
        self._until = clock() + window_s
        threading.Thread(target=self._serve, daemon=True).start()

    def view(self) -> dict[str, Any]:
        with self._lock:
            guest, live = self.guest, self.state in (WAITING, ASKED)
            return {
                "state": self.state,
                "code": self.code if self.state == WAITING else None,
                "name": guest["name"] if guest else None,
                "from": guest["host"] if guest else None,
                "seconds": max(0, round(self._until - self._clock())) if live else None,
                "detail": self.detail,
            }

    def answer(self, allow: bool) -> None:
        with self._lock:
            if self.state != ASKED or self.guest is None:
                raise MeshError("não tem ninguém esperando resposta neste convite")
            if not allow:
                self.state = DENIED
            else:
                self._accept(self.guest)  # erro aqui deixa o pedido em aberto, para repetir
                self.state = ACCEPTED
            self._until = self._clock() + AFTER_S

    def close(self, wait_s: float = 0.0) -> None:
        """`wait_s`: já respondido, espera o outro ouvir antes de fechar a porta."""
        if self.state in (ACCEPTED, DENIED):
            self.heard.wait(wait_s)
        with self._lock:
            if self.state in (WAITING, ASKED):
                self.state = CLOSED
            self._until = 0.0

    def _serve(self) -> None:
        with self._sock:
            while self._clock() < self._until:
                try:
                    sock, _where = self._sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                with sock, suppress(OSError, MeshError, ValueError):
                    reply = self._talk(_read_line(sock))
                    sock.sendall(json.dumps(reply).encode() + b"\n")
                    if reply["state"] in (ACCEPTED, DENIED):
                        self.heard.set()
        with self._lock:
            if self.state in (WAITING, ASKED):
                self.state = CLOSED
                self.detail = self.detail or "O código venceu. Mostre outro."

    def _talk(self, asked: dict[str, Any]) -> dict[str, Any]:
        card, nonce = asked.get("card"), asked.get("nonce")
        # Só ASCII: um caractere partido ao meio não vira bytes e derrubaria o convite.
        good = isinstance(card, str) and card.isascii()
        good = good and isinstance(nonce, str) and bool(NONCE_RE.fullmatch(nonce))
        with self._lock:
            if not good or not _same(_seal(self._secret, "pedido", nonce, card), asked.get("mac")):
                self._wrong += 1
                if self._wrong >= MAX_WRONG:
                    self.detail = "Muitas tentativas com código errado. Fechei o convite."
                    self._until = 0.0
                return {"state": "WRONG"}
            state, mine = self.state, ""
            if self.guest is None and self.state == WAITING:
                try:
                    found = fleet.read_card(card)
                    self._check(found)
                    self.guest, self.state = found, ASKED
                    state = ASKED
                except MeshError as exc:
                    self.detail, state = str(exc), REFUSED
            elif self.guest is None or self.guest["card"] != card:
                state = "BUSY"
            elif state == ACCEPTED:
                mine = self._card
            seal = _seal(self._secret, "resposta", nonce, state, mine)
            return {"state": state, "card": mine, "mac": seal}


def enter(
    code: str,
    card: str,
    accept: Callable[[dict[str, Any]], None],
    say: Callable[[str], None] = lambda _state: None,
    stop: Callable[[], bool] = lambda: False,
    loopback: bool = False,
    window_s: float = WINDOW_S,
) -> dict[str, Any]:
    """O lado que digita. Só volta depois que a pessoa responde lá, com o cartão de lá aceito."""
    host, port, secret = read_code(code, loopback)
    end, reached = time.monotonic() + window_s, False
    while time.monotonic() < end and not stop():
        nonce = secrets.token_hex(16)
        asked = {"card": card, "nonce": nonce, "mac": _seal(secret, "pedido", nonce, card)}
        try:
            with socket.create_connection((host, port), timeout=WAIT_S) as sock:
                sock.sendall(json.dumps(asked).encode() + b"\n")
                reply = _read_line(sock)
        except (OSError, MeshError) as exc:
            if reached and not isinstance(exc, ConnectionRefusedError):
                time.sleep(POLL_S)  # o Wi-Fi piscou; o convite continua lá
                continue
            if reached:
                raise Answered("o outro aparelho fechou o convite; nada mudou aqui") from exc
            raise MeshError(
                "não achei o outro aparelho. Os dois precisam estar no mesmo Wi-Fi, e o código "
                "precisa estar na tela dele"
            ) from exc
        state, theirs = reply.get("state"), reply.get("card")
        if state == "WRONG":
            raise MeshError("o outro aparelho não aceitou esse código; veja se ele mostrou outro")
        texts = isinstance(state, str) and isinstance(theirs, str)
        if not texts or not (state + theirs).isascii():
            raise MeshError("resposta estranha do outro aparelho; não entrei")
        if not _same(_seal(secret, "resposta", nonce, state, theirs), reply.get("mac")):
            raise MeshError("a resposta não veio do aparelho que mostrou o código; não entrei")
        if state == ACCEPTED:
            found = fleet.read_card(theirs)
            accept(found)
            return found
        if state == DENIED:
            raise Answered("o outro aparelho disse não")
        if state == REFUSED:
            raise Answered("o outro aparelho não pôde aceitar este; o motivo está na tela dele")
        if state != ASKED:
            raise Answered("outro celular já usou esse código, ou ele venceu; mostre outro lá")
        reached = True
        say(state)
        time.sleep(POLL_S)
    raise Answered("ninguém respondeu a tempo no outro aparelho")


def new_place() -> tuple[int, bytes]:
    """Porta e segredo para o QR. A porta é a que o celular vai abrir, e só depois de ler."""
    return 20000 + secrets.randbelow(12000), secrets.token_bytes(8)


def _sweep(host: str, port: int, stop: Callable[[], bool]) -> list[str]:
    """Quem, na mesma rede de casa (254 endereços), atende nesta porta. Só conecta, não fala."""
    near = ipaddress.ip_network(f"{host}/24", strict=False)
    if near.is_loopback:
        near = ipaddress.ip_network(f"{host}/32")
    found: list[str] = []
    with selectors.DefaultSelector() as chooser:
        for address in near.hosts():
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setblocking(False)
            sock.connect_ex((str(address), port))
            chooser.register(sock, selectors.EVENT_WRITE, str(address))
        end = time.monotonic() + SWEEP_S
        while chooser.get_map() and time.monotonic() < end and not stop():
            for key, _event in chooser.select(0.1):
                sock = key.fileobj
                if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:  # type: ignore[union-attr]
                    with suppress(OSError):
                        sock.getpeername()  # type: ignore[union-attr]
                        found.append(key.data)
                chooser.unregister(sock)
                sock.close()  # type: ignore[union-attr]
        for key in list(chooser.get_map().values()):
            key.fileobj.close()  # type: ignore[union-attr]
    return found


def seek(
    host: str,
    port: int,
    secret: bytes,
    card: str,
    accept: Callable[[dict[str, Any]], None],
    say: Callable[[str], None] = lambda _state: None,
    stop: Callable[[], bool] = lambda: False,
    loopback: bool = False,
    window_s: float = WINDOW_S,
) -> dict[str, Any] | None:
    """Procura o celular que leu o QR e entra nele. None: o prazo acabou, ou mandaram parar.

    Quem chama é o computador: nenhuma porta abre nele, e o firewall dele não precisa mudar. Outro
    programa que atenda na mesma porta não passa, porque não sabe o segredo.
    """
    end = time.monotonic() + window_s
    while time.monotonic() < end and not stop():
        for there in _sweep(host, port, stop):
            code = make_code(there, port, secret)
            left = end - time.monotonic()
            try:
                return enter(code, card, accept, say, stop, loopback, left)
            except Answered:
                if stop():
                    return None
                raise
            except MeshError:
                continue
        time.sleep(0.5)
    return None


def endpoint(found: dict[str, Any]) -> pairing.Endpoint | None:
    """O endereço do cartão; None quando quem entra só chama, como um PC sem servidor SSH."""
    if not found["host"]:
        return None
    return pairing.make_endpoint(found["host"], found["port"], found["user"], found["hostkey"])
