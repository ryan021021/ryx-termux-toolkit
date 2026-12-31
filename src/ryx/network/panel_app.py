"""O painel como app do celular: porta fixa, sessão que dura e convite de uso único (ADR-0012).

A sessão fica em `state/painel.json`, 0600, fora do backup. Quem lê o arquivo já é dono do Termux.
O convite vale 10 minutos e um acesso; no disco fica só o SHA-256 dele.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from pathlib import Path

from ryx.core.locks import LockBusy, exclusive
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.state import save_state

VERSION = 1
PORT = 8765
INVITE_S = 600
SERVICE = "painel"
SESSION_RE = re.compile(r"[A-Za-z0-9_-]{43}")


def key_path(paths: Paths) -> Path:
    return paths.state_dir / "painel.json"


def _invite_path(paths: Paths) -> Path:
    return paths.state_dir / "painel-convite.json"


def load(paths: Paths) -> tuple[int, str] | None:
    path = key_path(paths)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        port, session = data["port"], data["session"]
        ok = type(port) is int and 1024 <= port <= 65535 and SESSION_RE.fullmatch(session)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        ok = False
    if not ok:  # sem citar o conteúdo: tem a sessão
        raise UserError(f"{path} ilegível; apague o arquivo e rode: ryx app open")
    return port, session


def key(paths: Paths) -> tuple[int, str]:
    """(porta, sessão) do app, criada na primeira vez."""
    found = load(paths)
    if found is None:
        found = PORT, secrets.token_urlsafe(32)
        save_state(key_path(paths), {"version": VERSION, "port": found[0], "session": found[1]})
    return found


def forget(paths: Paths) -> None:
    """Quem estava dentro sai: a próxima partida cria outra sessão."""
    for path in (key_path(paths), _invite_path(paths)):
        path.unlink(missing_ok=True)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def invite(paths: Paths) -> str:
    """Endereço para entrar uma vez. Um convite novo cancela o anterior."""
    port, _session = key(paths)
    token = secrets.token_urlsafe(32)
    save_state(_invite_path(paths), {"digest": _digest(token), "until": time.time() + INVITE_S})
    return f"http://127.0.0.1:{port}/?token={token}"


def redeem(paths: Paths, token: str) -> bool:
    path = _invite_path(paths)
    try:
        with exclusive(path.with_suffix(".lock"), 2.0):
            data = json.loads(path.read_text(encoding="utf-8"))
            left = data["until"] - time.time()
            good = 0 < left <= INVITE_S and secrets.compare_digest(data["digest"], _digest(token))
            if good:
                path.unlink()
            return good
    except (OSError, ValueError, KeyError, TypeError, RecursionError, LockBusy):
        return False
