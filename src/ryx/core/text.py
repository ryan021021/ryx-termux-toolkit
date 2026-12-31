"""Texto que veio de fora, pronto para o terminal e para o log."""

from __future__ import annotations

import re

PRINTABLE_LIMIT = 300


ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[ -/]*[0-~])")


def printable(value: object, limit: int = PRINTABLE_LIMIT) -> str:
    """Sem caracteres de controle e com tamanho máximo: não mexe no terminal nem forja linha."""
    text = "".join(ch if ch.isprintable() else "?" for ch in str(value)[: limit + 1])
    return text if len(text) <= limit else text[:limit] + "…"


def uncolor(text: str) -> str:
    """Tira cor e ordem de terminal inteiras: sem isso, sobra "[94m" colado no endereço."""
    return ESCAPES.sub("", text)
