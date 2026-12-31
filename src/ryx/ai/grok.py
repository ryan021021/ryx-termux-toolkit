"""Conta da xAI (Grok) guardada neste aparelho: chave, modelo, teto e a conta de perguntas do dia.

A chave fica na pasta de estado, com permissão 0600, fora do backup. O teto diário é contado aqui,
antes de cada pedido: a xAI cobra por uso, e um agente em laço gastaria sem ninguém ver.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from ryx.core import capabilities
from ryx.core.locks import LockBusy, exclusive
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.state import save_state

VERSION = 1
URL = "https://api.x.ai"
DEFAULT_MODEL = "grok-4.3"  # o de menor preço na lista oficial em 30/12/2026
DEFAULT_REPLY_TOKENS = 1024
MAX_REPLY_TOKENS = 8192
DEFAULT_DAILY = 50
MAX_DAILY = 2000
KEY_RE = re.compile(r"[\x21-\x7e]{20,512}")
MODEL_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,79}")


@dataclass(frozen=True)
class Settings:
    key: str = field(repr=False)
    model: str = DEFAULT_MODEL
    max_tokens: int = DEFAULT_REPLY_TOKENS
    daily: int = DEFAULT_DAILY


def secret_path(paths: Paths) -> Path:
    return paths.state_dir / "grok.json"


def _count_path(paths: Paths) -> Path:
    return paths.state_dir / "grok-uso.json"


def check(settings: Settings) -> Settings:
    if not KEY_RE.fullmatch(settings.key):
        raise UserError("isso não parece uma chave da xAI: sem espaço nem acento")
    if not MODEL_RE.fullmatch(settings.model):
        raise UserError("nome de modelo inválido")
    if not 1 <= settings.max_tokens <= MAX_REPLY_TOKENS:
        raise UserError(f"--max-tokens: use de 1 a {MAX_REPLY_TOKENS}")
    if not 1 <= settings.daily <= MAX_DAILY:
        raise UserError(f"--daily: use de 1 a {MAX_DAILY} perguntas por dia")
    return settings


def load(paths: Paths) -> Settings | None:
    path = secret_path(paths)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        texts, sizes = (data["key"], data["model"]), (data["max_tokens"], data["daily"])
        if not all(isinstance(text, str) for text in texts):
            raise ValueError
        if not all(type(size) is int for size in sizes):
            raise ValueError
        return check(Settings(*texts, *sizes))
    except (OSError, ValueError, KeyError, TypeError, RecursionError, UserError):
        # Sem encadear nem citar o conteúdo: tem a chave.
        raise UserError(f"{path} ilegível ou inválido; rode de novo: ryx ai grok-set") from None


def save(paths: Paths, settings: Settings) -> None:
    check(settings)
    data = {
        "version": VERSION,
        "key": settings.key,
        "model": settings.model,
        "max_tokens": settings.max_tokens,
        "daily": settings.daily,
    }
    save_state(secret_path(paths), data)


def remove(paths: Paths) -> bool:
    found = secret_path(paths).exists()
    secret_path(paths).unlink(missing_ok=True)
    return found


def _used(path: Path, today: str) -> int:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data["count"] if data["day"] == today and type(data["count"]) is int else 0
    except FileNotFoundError:
        return 0
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        # Conta ilegível não libera gasto: a pessoa decide.
        raise UserError(f"{path} ilegível; apague o arquivo para zerar a conta do dia") from None


def used_today(paths: Paths) -> int:
    return _used(_count_path(paths), capabilities.utcnow().date().isoformat())


def spend(paths: Paths, daily: int) -> None:
    """Conta uma pergunta antes de mandar. Pergunta que falha também conta: pode ter custado."""
    path = _count_path(paths)
    today = capabilities.utcnow().date().isoformat()
    try:
        with exclusive(path.with_suffix(".lock"), 5.0):
            count = _used(path, today)
            if count >= daily:
                raise UserError(
                    f"o Grok chegou ao teto de {daily} perguntas de hoje; mude com ryx ai grok-set"
                )
            save_state(path, {"day": today, "count": count + 1})
    except LockBusy as exc:
        raise UserError(f"a conta de uso do Grok está ocupada; {exc}") from exc
