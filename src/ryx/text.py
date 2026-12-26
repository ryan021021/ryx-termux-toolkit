"""Texto que veio de fora, pronto para o terminal e para o log."""

from __future__ import annotations

PRINTABLE_LIMIT = 300


def printable(value: object, limit: int = PRINTABLE_LIMIT) -> str:
    """Sem caracteres de controle e com tamanho máximo: não mexe no terminal nem forja linha."""
    text = "".join(ch if ch.isprintable() else "?" for ch in str(value)[: limit + 1])
    return text if len(text) <= limit else text[:limit] + "…"
