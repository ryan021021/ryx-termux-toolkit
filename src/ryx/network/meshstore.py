"""Os arquivos da rede em disco: versão, leitura conferida, pasta só do dono e trava."""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ryx.core.locks import KERNEL_LOCK, LockBusy, exclusive
from ryx.core.paths import MeshFiles, Paths, mesh_files
from ryx.core.state import save_state
from ryx.network.errors import MeshBusy, StoreError

MESH_VERSION = 1
LOCK_WAIT_S = 1.0
LOCK_STALE_S = 30  # só onde não há flock
Clock = Callable[[], float]
Runner = Callable[..., "subprocess.CompletedProcess[Any]"]


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def read_json(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:
        raise StoreError(path, what, exc) from exc


def _drop_stale_lock(lock: Path) -> None:
    """Sem flock (Windows), trava de processo morto só sai pela idade do arquivo."""
    try:
        if time.time() - lock.stat().st_mtime > LOCK_STALE_S:
            lock.unlink(missing_ok=True)
    except OSError:
        pass


@contextmanager
def locked(files: MeshFiles) -> Iterator[None]:
    """Um processo por vez: o nonce e os pares nunca são gravados por dois ao mesmo tempo."""
    _private_dir(files.root)
    if not KERNEL_LOCK:
        _drop_stale_lock(files.lock)
    try:
        with exclusive(files.lock, LOCK_WAIT_S):
            yield
    except LockBusy as exc:
        raise MeshBusy("mesh ocupado por outro processo; tente de novo") from exc


def save_peers(paths: Paths, peers: dict[str, dict[str, Any]]) -> None:
    save_state(mesh_files(paths).peers, {"version": MESH_VERSION, "peers": peers})
