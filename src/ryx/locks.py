"""Trava entre processos que some junto com o dono.

O Android encerra processos com o sinal 9, que não deixa rodar limpeza nenhuma. Uma trava feita só
da existência do arquivo ficaria para trás e pararia a fila até alguém apagá-la. O `flock` é do
kernel: solta sozinho quando o processo morre, e o arquivo que sobra não quer dizer nada.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: sem flock, vale a existência do arquivo
    fcntl = None  # type: ignore[assignment]


class LockBusy(RuntimeError):
    """Outro processo está com a trava."""


@contextmanager
def exclusive(path: Path) -> Iterator[None]:
    """Entra sozinho ou levanta `LockBusy` na hora; não espera."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if fcntl is None:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise LockBusy(f"se nenhuma estiver rodando, apague {path}") from exc
        try:
            yield
        finally:
            os.close(fd)
            path.unlink(missing_ok=True)
        return
    # O arquivo nunca é apagado: apagar abriria uma janela com dois donos em arquivos diferentes.
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LockBusy("tente de novo daqui a pouco") from exc
        yield
    finally:
        os.close(fd)
