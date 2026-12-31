"""Regras fixas: responde aqui mesmo, sem modelo e sem rede."""

from __future__ import annotations

import json

from ryx.ai.providers import (
    DEFAULT_TOKENS,
    HEALTHY,
    MAX_TOKENS,
    PROPOSE,
    ProviderError,
    Reply,
    Status,
    check_prompt,
)
from ryx.work.kinds import KINDS


class Rules:
    """Sem IA: reconhece `TIPO ARQUIVO`. Sempre disponível e sempre dá a mesma resposta."""

    name = "rules"
    supports = frozenset({PROPOSE})
    external = False
    default_tokens = DEFAULT_TOKENS
    top_tokens = MAX_TOKENS

    def probe(self) -> Status:
        return Status(HEALTHY, "regras fixas, sem modelo e sem rede")

    def generate(self, prompt: str, max_tokens: int) -> Reply:
        raise ProviderError("unsupported", "o adaptador rules não gera texto")

    def propose(self, request: str) -> Reply:
        check_prompt(request)
        kind, _, path = request.strip().partition(" ")
        if kind not in KINDS or not path.strip():
            known = ", ".join(sorted(KINDS))
            raise ProviderError("invalid", f"rules só entende 'TIPO ARQUIVO', com TIPO: {known}")
        return Reply(json.dumps({"kind": kind, "path": path.strip()}), "end")
