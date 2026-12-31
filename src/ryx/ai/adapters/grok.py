"""Grok, com a chave da pessoa e o teto de gasto dela."""

from __future__ import annotations

import http.client
from collections.abc import Callable, Mapping, Sequence
from urllib.parse import urlsplit

from ryx.ai import grok as xai
from ryx.ai.adapters.colab import SYSTEM
from ryx.ai.adapters.llama import LlamaServer, count
from ryx.ai.providers import (
    AUTHENTICATION_REQUIRED,
    CHAT,
    CONFIGURATION_REQUIRED,
    DEFAULT_TOKENS,
    DEGRADED,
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

TICKS_PER_USD = 10_000_000_000


class Grok(LlamaServer):
    """API da xAI, com a chave que a pessoa guardou. `spend` conta e barra antes de cada pedido."""

    name = "grok"
    supports = frozenset({GENERATE, CHAT})
    external = True
    top_tokens = xai.MAX_REPLY_TOKENS
    who = "Grok"
    auth_hint = "a xAI recusou a chave: rode ryx ai grok-set"

    def __init__(
        self,
        saved: xai.Settings | None,
        timeout_s: float,
        spend: Callable[[], None] = lambda: None,
        url: str = xai.URL,
    ) -> None:
        super().__init__(url if saved else "", timeout_s, saved.key if saved else "")
        self._model = saved.model if saved else ""
        self._spend = spend
        self.default_tokens = saved.max_tokens if saved else DEFAULT_TOKENS

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        where = urlsplit(self._url)
        if where.scheme == "https" and where.hostname:
            return http.client.HTTPSConnection(where.hostname, where.port or 443, timeout=timeout)
        return super()._connection(timeout)

    def probe(self) -> Status:
        """Lista os modelos da chave: prova a chave sem gerar nada."""
        if not self._url:
            hint = "gasta a sua conta da xAI; ligue com: ryx ai grok-set --apply --yes"
            return Status(CONFIGURATION_REQUIRED, hint)
        try:
            items = self._call("GET", "/v1/models", None, PROBE_TIMEOUT_S * 3).get("data")
        except ProviderError as exc:
            if exc.code == "auth":
                return Status(AUTHENTICATION_REQUIRED, str(exc))
            return Status(UNAVAILABLE if exc.retry else FAILED, str(exc))
        names = [x.get("id") for x in items if isinstance(x, dict)] if type(items) is list else []
        if names and self._model not in names:
            return Status(DEGRADED, f"a chave vale, mas a xAI não lista o modelo {self._model}")
        return Status(HEALTHY, "a chave vale; a geração só é provada ao usar", self._model)

    def chat(
        self, messages: Sequence[Mapping[str, str]], max_tokens: int, system: str = SYSTEM
    ) -> Reply:
        if not self._url:
            raise ProviderError("invalid", "grok não configurado: rode ryx ai grok-set")
        self._spend()
        body = {
            "model": self._model,
            "instructions": system,
            "input": [{"role": item["role"], "content": item["content"]} for item in messages],
            "max_output_tokens": max_tokens,
            "store": False,  # a xAI não guarda a conversa para depois
        }
        data = self._call("POST", "/v1/responses", body, self._timeout)
        output = data.get("output")
        parts = []
        for item in output if isinstance(output, list) else []:
            content = item.get("content") if isinstance(item, dict) else None
            if not isinstance(content, list) or item.get("type") != "message":
                continue
            parts += [x.get("text") for x in content if isinstance(x, dict)]
        text = "\n".join(part for part in parts if isinstance(part, str)).strip()
        stop = {"completed": "end", "incomplete": "limit"}.get(str(data.get("status")), "unknown")
        if not text:
            why = "o modelo gastou o teto pensando: aumente --max-tokens"
            raise ProviderError("bad_response", why if stop == "limit" else "resposta sem texto")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        ticks = count(usage.get("cost_in_usd_ticks"))
        return Reply(
            clean(text),
            stop,
            count(usage.get("input_tokens", usage.get("prompt_tokens"))),
            count(usage.get("output_tokens", usage.get("completion_tokens"))),
            None if ticks is None else ticks / TICKS_PER_USD,
        )

    def generate(self, prompt: str, max_tokens: int) -> Reply:
        check_prompt(prompt, max_tokens, self.top_tokens)
        return self.chat([{"role": "user", "content": prompt}], max_tokens)

    def propose(self, request: str) -> Reply:
        raise ProviderError("unsupported", "o adaptador grok não propõe tarefa")
