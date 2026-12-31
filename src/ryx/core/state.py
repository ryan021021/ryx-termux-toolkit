"""Estado do ryx em JSON: escrita atômica, permissão 0600, versão checada."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import IO, Any

from ryx.core.locks import LockBusy, exclusive

STATE_VERSION = 1
LOCK_NAME = "state.lock"
LOCK_WAIT_S = 5.0


class StateError(RuntimeError):
    """Estado ilegível ou de uma versão que este ryx não entende."""


def empty_state() -> dict[str, Any]:
    return {"version": STATE_VERSION, "shell": {}, "backups": [], "automation": {}}


def _check_shapes(path: Path, data: dict[str, Any]) -> None:
    shell, backups = data["shell"], data["backups"]
    if not isinstance(shell, dict) or not all(isinstance(v, dict) for v in shell.values()):
        raise StateError(f"{path}: formato inválido em 'shell' (esperado um objeto de objetos)")
    if not isinstance(backups, list):
        raise StateError(f"{path}: formato inválido em 'backups' (esperada uma lista)")
    runs = data["automation"]
    if not isinstance(runs, dict) or not all(isinstance(v, dict) for v in runs.values()):
        raise StateError(
            f"{path}: formato inválido em 'automation' (esperado um objeto de objetos)"
        )


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return empty_state()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:  # ValueError cobre JSON e UTF-8 inválidos
        raise StateError(f"{path}: ilegível ({exc}). Mova o arquivo e rode de novo.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("version"), int):
        raise StateError(f"{path}: formato desconhecido")
    if data["version"] > STATE_VERSION:
        raise StateError(f"{path}: versão {data['version']} é mais nova que este ryx")
    merged = {**empty_state(), **data}
    _check_shapes(path, merged)
    return merged


def flush_to_disk(handle: IO[Any]) -> None:
    """Manda o conteúdo ao disco antes do rename; sem isso, faltar energia pode deixar vazio."""
    handle.flush()
    os.fsync(handle.fileno())


def flush_folder(folder: Path) -> None:
    """Fixa o rename. Há sistema de arquivos que recusa; aí o arquivo antigo pode voltar."""
    if os.name != "posix":
        return
    with suppress(OSError):
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def save_state(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".state-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.write("\n")
            flush_to_disk(handle)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    flush_folder(path.parent)


def update_state(path: Path, change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """Lê, muda e grava com trava: sem ela, o cron e um comando à mão apagam a mudança do outro."""
    try:
        with exclusive(path.with_name(LOCK_NAME), LOCK_WAIT_S):
            data = load_state(path)
            change(data)
            save_state(path, data)
            return data
    except LockBusy as exc:
        raise StateError(f"{path}: outro ryx está gravando o estado; {exc}") from exc


def write_atomic(path: Path, text: str) -> None:
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".ryx-rc-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            flush_to_disk(handle)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    flush_folder(path.parent)
