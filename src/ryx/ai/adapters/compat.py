"""Qualquer serviço que fala a API da OpenAI, com a chave que a pessoa ligou."""

from __future__ import annotations

import http.client
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from ryx.ai import accounts
from ryx.ai.adapters.colab import SYSTEM, Colab
from ryx.ai.adapters.llama import LlamaServer
from ryx.ai.providers import (
    AUTHENTICATION_REQUIRED,
    CHAT,
    DEGRADED,
    FAILED,
    GENERATE,
    HEALTHY,
    PROBE_TIMEOUT_S,
    UNAVAILABLE,
    ProviderError,
    Reply,
    Status,
)


class Compat(Colab):
    """Serviço que fala o protocolo da OpenAI, com a conta que a pessoa ligou em `ryx accounts`."""

    supports = frozenset({GENERATE, CHAT})
    top_tokens = accounts.MAX_REPLY_TOKENS
    max_reply = 8 * 1024 * 1024  # a lista de modelos do OpenRouter passa de 1 MiB

    def __init__(
        self,
        account: accounts.Account,
        timeout_s: float,
        spend: Callable[[], None] = lambda: None,
        fresh: Callable[[], str] | None = None,
    ) -> None:
        LlamaServer.__init__(self, account.url, timeout_s, account.key)
        self._fresh = fresh
        found = accounts.PROVIDERS[account.provider]
        self.name, self.who = account.brain, account.name
        self.external = not account.local
        self.default_tokens, self._model = account.max_tokens, account.model
        self._field, self._spend = found.limit_field, spend
        self._prefix = urlsplit(account.url).path
        self.auth_hint = f"a conta {account.name} foi recusada: ligue de novo em ryx accounts"
        self.missing_hint = f"a conta {account.name} não tem esse modelo ou endereço"
        self.down_hint = "; o programa do modelo está ligado?" if account.local else ""

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        where = urlsplit(self._url)
        secure = where.scheme == "https"
        kind = http.client.HTTPSConnection if secure else http.client.HTTPConnection
        return kind(where.hostname or "", where.port, timeout=timeout)

    def _call(self, method: str, path: str, body: object, timeout: float) -> dict[str, Any]:
        if self._fresh is not None:  # chave que vence logo: um bot fica dias com esta conta aberta
            self._key = self._fresh()
        return super()._call(method, path, body, timeout)

    def models(self) -> list[dict[str, Any]]:
        return accounts.read_models(
            self._call("GET", f"{self._prefix}/models", None, PROBE_TIMEOUT_S * 4).get("data")
        )

    def probe(self) -> Status:
        """Lista os modelos: em quase todo serviço isso prova a chave, sem gerar nada."""
        try:
            found = self.models()
        except ProviderError as exc:
            if exc.code == "auth":
                return Status(AUTHENTICATION_REQUIRED, str(exc))
            return Status(UNAVAILABLE if exc.retry else FAILED, str(exc))
        if found and self._model not in {item["id"] for item in found}:
            return Status(DEGRADED, f"responde, mas não lista o modelo {self._model}")
        return Status(HEALTHY, "responde; a geração só é provada ao usar", self._model)

    def chat(
        self, messages: Sequence[Mapping[str, str]], max_tokens: int, system: str = SYSTEM
    ) -> Reply:
        self._spend()
        body = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, *messages],
            self._field: max_tokens,
            "stream": False,
        }
        path = f"{self._prefix}/chat/completions"
        return self._read_chat(self._call("POST", path, body, self._timeout))

    def propose(self, request: str) -> Reply:
        raise ProviderError("unsupported", f"{self.name} não propõe tarefa")

    def trade_code(self, body: Mapping[str, str]) -> str:
        """Fim do login direto: troca o código, que vale uma vez, pela chave da pessoa."""
        try:
            data = self._call("POST", f"{self._prefix}/auth/keys", dict(body), PROBE_TIMEOUT_S * 4)
        except ProviderError as exc:
            if exc.code == "auth" or not exc.retry:
                why = "o código venceu ou já foi usado: entre de novo"
                raise ProviderError("auth", why) from exc
            raise
        key = data.get("key")
        if not isinstance(key, str) or not accounts.KEY_RE.fullmatch(key):
            raise ProviderError("bad_response", "o serviço não devolveu a chave")
        return key
