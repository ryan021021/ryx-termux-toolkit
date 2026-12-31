"""Gemini, com os modelos grátis do Colab. Nunca passa para um pago."""

from __future__ import annotations

import http.client
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from ryx.ai.adapters.llama import LlamaServer, count
from ryx.ai.colab import MAX_REPLY_TOKENS, Settings
from ryx.ai.providers import (
    AUTHENTICATION_REQUIRED,
    CHAT,
    CONFIGURATION_REQUIRED,
    DEFAULT_TOKENS,
    FAILED,
    GENERATE,
    HEALTHY,
    PROBE_TIMEOUT_S,
    UNAVAILABLE,
    ProviderError,
    Reply,
    Status,
    check_prompt,
    clean,
)


def money(value: object) -> float | None:
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return float(value) if number and 0 <= value < 1e6 else None  # type: ignore[arg-type,operator]


SYSTEM = "Responda em português, direto e sem inventar. Se não souber, diga que não sabe."


class Colab(LlamaServer):
    """`llama-server` que a pessoa ligou num notebook do Colab, atrás de um túnel HTTPS.

    O pedido e o token saem do aparelho, só para o endereço guardado com `ryx ai colab-set`.
    """

    name = "colab"
    supports = frozenset({GENERATE, CHAT})
    external = True
    top_tokens = MAX_REPLY_TOKENS
    who = "servidor do Colab"
    auth_hint = "o servidor do Colab recusou o token: rode ryx ai colab-set"
    down_hint = "; a sessão do Colab pode ter acabado"

    def __init__(self, saved: Settings | None, timeout_s: float) -> None:
        super().__init__(saved.url if saved else "", timeout_s, saved.token if saved else "")
        self._model = saved.model if saved else ""
        self.default_tokens = saved.max_tokens if saved else DEFAULT_TOKENS

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        where = urlsplit(self._url)
        if where.scheme == "https" and where.hostname:
            return http.client.HTTPSConnection(where.hostname, where.port or 443, timeout=timeout)
        return super()._connection(timeout)

    def model(self) -> str | None:
        """O modelo que o servidor diz ter carregado, ou None se ele não disser."""
        items = self._call("GET", "/v1/models", None, PROBE_TIMEOUT_S * 3).get("data")
        first = items[0] if isinstance(items, list) and items else None
        name = first.get("id") if isinstance(first, dict) else None
        return clean(name).replace("\n", " ")[:200] if isinstance(name, str) and name else None

    def probe(self) -> Status:
        if not self._url:
            hint = "rode: ryx ai colab-set --url ENDEREÇO --apply --yes"
            return Status(CONFIGURATION_REQUIRED, hint)
        try:
            name = self.model()
        except ProviderError as exc:
            if exc.code == "auth":
                return Status(AUTHENTICATION_REQUIRED, str(exc))
            return Status(UNAVAILABLE if exc.retry else FAILED, str(exc))
        return Status(HEALTHY, "responde; o token e a geração só são provados ao usar", name)

    def chat(
        self, messages: Sequence[Mapping[str, str]], max_tokens: int, system: str = SYSTEM
    ) -> Reply:
        if not self._url:
            raise ProviderError("invalid", "colab não configurado: rode ryx ai colab-set")
        body = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, *messages],
            "max_tokens": max_tokens,
            "temperature": 0.6,
            "stream": False,
        }
        return self._read_chat(self._call("POST", "/v1/chat/completions", body, self._timeout))

    @staticmethod
    def _read_chat(data: Mapping[str, Any]) -> Reply:
        choices = data.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else None
        message = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(choice, dict) or not isinstance(message, dict):
            raise ProviderError("bad_response", "resposta com formato inesperado")
        text, thinking = message.get("content"), message.get("reasoning_content")
        stop = {"stop": "end", "length": "limit"}.get(str(choice.get("finish_reason")), "unknown")
        if not isinstance(text, str) or not text.strip():
            why = "o modelo gastou o teto pensando: aumente --max-tokens"
            raise ProviderError("bad_response", why if stop == "limit" else "resposta sem texto")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        return Reply(
            clean(text),
            stop,
            count(usage.get("prompt_tokens")),
            count(usage.get("completion_tokens")),
            money(usage.get("cost")),
            thinking=clean(thinking) if isinstance(thinking, str) else "",
        )

    def generate(self, prompt: str, max_tokens: int) -> Reply:
        check_prompt(prompt, max_tokens, self.top_tokens)
        return self.chat([{"role": "user", "content": prompt}], max_tokens)

    def propose(self, request: str) -> Reply:
        raise ProviderError("unsupported", "o adaptador colab não propõe tarefa")
