"""Quem pode responder a agente, bot e conversa: um nome só para cada, conferido num lugar só."""

from __future__ import annotations

import argparse

from ryx.ai import accounts
from ryx.core.config import AI_ADAPTERS
from ryx.core.outcome import UserError
from ryx.core.paths import Paths

MESH = "mesh"
WRITERS = tuple(name for name in AI_ADAPTERS if name != "rules")  # rules não escreve texto
NAMES = {
    MESH: "Outro aparelho seu",
    "llama": "Modelo neste aparelho",
    "colab": "Seu Google Colab",
    "claude": "Claude Code",
    "grok": "Grok, da xAI",
}


def valid(name: object) -> bool:
    """Forma do nome. Se a conta existe, só dá para saber na hora de usar."""
    if not isinstance(name, str):
        return False
    account = name.removeprefix(accounts.PREFIX)
    return name in (MESH, *WRITERS) or (
        account != name and accounts.NAME_RE.fullmatch(account) is not None
    )


def argument(text: str) -> str:
    """Tipo do argparse."""
    if not valid(text):
        raise argparse.ArgumentTypeError(
            f"use mesh, {', '.join(WRITERS)} ou conta:NOME (veja ryx accounts list)"
        )
    return text


def label(name: str) -> str:
    return NAMES.get(name) or name.removeprefix(accounts.PREFIX)


def stays(paths: Paths, name: str) -> bool:
    """O modelo roda aqui mesmo? Conta que sumiu ou ilegível conta como de fora."""
    if name.startswith(accounts.PREFIX):
        try:
            return accounts.get(paths, name).local
        except UserError:
            return False
    return name == "llama"


def options(paths: Paths) -> list[tuple[str, str]]:
    """Para os menus: as contas da pessoa primeiro, depois o resto."""
    try:
        found = accounts.load(paths)
    except UserError:
        found = {}
    mine = [
        (account.brain, f"{account.name}: {account.model}{' (neste aparelho)' * account.local}")
        for account in found.values()
    ]
    return [*mine, *((name, NAMES[name]) for name in (MESH, *WRITERS))]
