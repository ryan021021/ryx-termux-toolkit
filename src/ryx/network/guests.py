"""Quem abre o painel deste celular de outro aparelho (ADR-0034): uma sessão por par, à parte.

O par entra pelo SSH dele e só alcança a porta do painel. Aqui fica a segunda porta: um convite de
um minuto e um uso vira uma sessão de 12 horas, presa àquele par e à porta que ele usa lá. A
permissão é relida em cada pedido, então tirar o par da rede fecha até o túnel que já estava aberto.
No disco fica só o SHA-256 de cada um, em `state/painel-pares.json`, 0600.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from pathlib import Path
from typing import Any

from ryx.core.locks import exclusive
from ryx.core.paths import Paths
from ryx.core.state import save_state
from ryx.network import mesh_tasks
from ryx.work.taskqueue import TaskError

ENTRY_S = 60
SESSION_S = 12 * 3600
LOW_PORT, HIGH_PORT = 1024, 65535

Clock = Any


def _path(paths: Paths) -> Path:
    return paths.state_dir / "painel-pares.json"


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def _load(paths: Paths) -> dict[str, dict[str, Any]]:
    """Arquivo ausente ou estragado: ninguém tem sessão."""
    try:
        found = json.loads(_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(found, dict):
        return {}
    return {key: item for key, item in found.items() if isinstance(item, dict)}


def _live(item: dict[str, Any], what: str, now: float, longest: int) -> bool:
    until = item.get(f"{what}_until")
    good = isinstance(until, (int, float)) and 0 < until - now <= longest
    return good and isinstance(item.get(what), str)


def issue(paths: Paths, peer_id: str, port: int, now: Clock = time.time) -> str:
    """Convite para este par. `port` é a do navegador de lá: o painel só aceita esse endereço."""
    token = secrets.token_urlsafe(32)
    with exclusive(_path(paths).with_suffix(".lock"), 2.0):
        found = _load(paths)
        entry = {"entry": _digest(token), "entry_until": now() + ENTRY_S, "entry_port": port}
        found[peer_id] = {**found.get(peer_id, {}), **entry}
        save_state(_path(paths), found)
    return token


def redeem(paths: Paths, token: str, port: int, now: Clock = time.time) -> str | None:
    """Troca o convite por uma sessão. Vale uma vez, e só pela porta que o par disse."""
    given = _digest(token)
    with exclusive(_path(paths).with_suffix(".lock"), 2.0):
        found = _load(paths)
        for peer_id, item in found.items():
            if not _live(item, "entry", now(), ENTRY_S) or item.get("entry_port") != port:
                continue
            if not secrets.compare_digest(item["entry"], given) or not _may(paths, peer_id):
                continue
            session = secrets.token_urlsafe(32)
            until = now() + SESSION_S
            found[peer_id] = {"session": _digest(session), "session_until": until, "port": port}
            save_state(_path(paths), found)
            return session
    return None


def _may(paths: Paths, peer_id: str) -> bool:
    try:
        return mesh_tasks.may_run(paths, peer_id, mesh_tasks.PANEL)
    except TaskError:
        return False


def who(paths: Paths, session: str, port: int, now: Clock = time.time) -> str | None:
    """De quem é esta sessão, se ela ainda vale e o par ainda pode."""
    given = _digest(session)
    for peer_id, item in _load(paths).items():
        if not _live(item, "session", now(), SESSION_S) or item.get("port") != port:
            continue
        if secrets.compare_digest(item["session"], given) and _may(paths, peer_id):
            return peer_id
    return None


def knows(paths: Paths, port: int, now: Clock = time.time) -> bool:
    """Algum par foi convidado a entrar por esta porta? Fora disso, o endereço é recusado."""
    if not LOW_PORT <= port <= HIGH_PORT:
        return False
    return any(
        (_live(item, "session", now(), SESSION_S) and item.get("port") == port)
        or (_live(item, "entry", now(), ENTRY_S) and item.get("entry_port") == port)
        for item in _load(paths).values()
    )
