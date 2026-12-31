"""Conversa com a API de bots do Telegram, só com a biblioteca padrão (ADR-0015).

O token faz parte do endereço de cada pedido. Por isso nenhum erro daqui leva o endereço, e a
exceção original é descartada em vez de encadeada.
"""

from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.request
from typing import Any

from ryx.core.logger import redact
from ryx.core.text import printable

API = "https://api.telegram.org"
TOKEN_RE = re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{30,100}")
MAX_BYTES = 4 * 1024 * 1024
MAX_TEXT = 4000  # o limite do Telegram é 4096
TIMEOUT_S = 20
POLL_S = 50  # o Telegram segura o pedido até chegar mensagem: quase nada de rede parado
BATCH = 20


class TelegramError(RuntimeError):
    """`code` é o do Telegram, ou None se nem houve resposta."""

    def __init__(self, text: str, code: int | None = None, retry_after: int | None = None) -> None:
        super().__init__(text)
        self.code, self.retry_after = code, retry_after


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None  # o endereço leva o token: não segue para outro lugar


class Telegram:
    def __init__(self, token: str, api: str = API) -> None:
        if not TOKEN_RE.fullmatch(token):
            raise TelegramError("isso não parece um token do BotFather (números:letras)")
        self._base = f"{api}/bot{token}/"
        self._opener = urllib.request.build_opener(_NoRedirect)

    def call(self, method: str, http_timeout: float = TIMEOUT_S, **params: Any) -> Any:
        request = urllib.request.Request(  # noqa: S310 - o esquema vem da constante
            self._base + method,
            json.dumps(params).encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        try:
            with self._opener.open(request, timeout=http_timeout) as answer:
                status, raw = answer.status, answer.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as exc:
            with exc:
                status = exc.code
                try:
                    raw = exc.read(MAX_BYTES + 1)
                except (OSError, http.client.HTTPException):
                    raw = b""
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise TelegramError(f"sem resposta do Telegram ({type(exc).__name__})") from None
        return self._result(status, raw)

    @staticmethod
    def _result(status: int, raw: bytes) -> Any:
        try:
            data = json.loads(raw) if len(raw) <= MAX_BYTES else None
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            raise TelegramError(f"resposta inesperada do Telegram (HTTP {status})", status)
        if data.get("ok") is True and "result" in data:
            return data["result"]
        extra = data.get("parameters")
        wait = extra.get("retry_after") if isinstance(extra, dict) else None
        raise TelegramError(
            f"o Telegram recusou ({status}): {redact(printable(data.get('description'), 200))}",
            status,
            wait if type(wait) is int and wait > 0 else None,
        )

    def updates(self, offset: int | None, wait_s: int = POLL_S) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "timeout": wait_s,
            "limit": BATCH,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            params["offset"] = offset
        found = self.call("getUpdates", http_timeout=wait_s + TIMEOUT_S, **params)
        if not isinstance(found, list):
            raise TelegramError("resposta inesperada do Telegram (lista de mensagens)")
        return [
            item for item in found if isinstance(item, dict) and type(item.get("update_id")) is int
        ]

    def send(
        self, chat: int, text: str, buttons: list[list[tuple[str, str]]] | None = None
    ) -> None:
        """Texto puro, sem formatação: nome de serviço ou registro nunca vira marcação."""
        params: dict[str, Any] = {
            "chat_id": chat,
            "text": text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "…",
            "link_preview_options": {"is_disabled": True},
        }
        if buttons:
            params["reply_markup"] = {
                "inline_keyboard": [
                    [{"text": label, "callback_data": data} for label, data in row]
                    for row in buttons
                ]
            }
        self.call("sendMessage", **params)
