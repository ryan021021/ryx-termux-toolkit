"""Trava entre processos que some junto com o dono.

O Android encerra processos com o sinal 9, que não deixa rodar limpeza nenhuma. Uma trava feita só
da existência do arquivo ficaria para trás e pararia a fila até alguém apagá-la. O `flock` é do
kernel: solta sozinho quando o processo morre, e o arquivo que sobra não quer dizer nada.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore[assignment]
try:
    import msvcrt  # Windows: a trava de um byte também é do sistema e morre com o processo
except ImportError:
    msvcrt = None  # type: ignore[assignment]


class LockBusy(RuntimeError):
    """Outro processo está com a trava."""


KERNEL_LOCK = fcntl is not None or msvcrt is not None
RETRY_S = 0.02


def _acquire_windows(path: Path) -> int:
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        os.close(fd)
        raise LockBusy("tente de novo daqui a pouco") from exc
    return fd


def _acquire(path: Path) -> int:
    if msvcrt is not None:
        return _acquire_windows(path)
    if fcntl is None:
        try:
            return os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise LockBusy(f"se nenhuma estiver rodando, apague {path}") from exc
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException as exc:
        os.close(fd)
        if isinstance(exc, BlockingIOError):
            raise LockBusy("tente de novo daqui a pouco") from exc
        raise
    return fd


@contextmanager
def exclusive(path: Path, wait_s: float = 0.0) -> Iterator[None]:
    """Entra sozinho ou levanta `LockBusy`: na hora, ou depois de tentar por `wait_s` segundos."""
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait_s
    while True:
        try:
            fd = _acquire(path)
            break
        except LockBusy:
            if time.monotonic() >= deadline:
                raise
        time.sleep(RETRY_S)
    try:
        yield
    finally:
        if msvcrt is not None:
            with suppress(OSError):  # fechar já solta; soltar antes evita a demora do Windows
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        os.close(fd)
        # Com flock o arquivo fica: apagar abriria uma janela com dois donos em arquivos diferentes.
        if not KERNEL_LOCK:
            path.unlink(missing_ok=True)
