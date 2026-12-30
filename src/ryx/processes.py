"""O que está rodando, lido de /proc. No Android só aparecem os processos do próprio Termux.

O argumento de um programa pode trazer senha: sai só o nome dele (e o do script, em `python x`).
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

PROC = Path("/proc")
RUNNERS = ("python", "node", "bash", "sh", "zsh", "ruby", "perl", "java", "deno", "bun")
NAME_CHARS = 60


def _name(folder: Path, short: str) -> str:
    try:
        words = (folder / "cmdline").read_bytes()[:4096].decode("utf-8", "replace").split("\0")
    except OSError:
        return short
    program = os.path.basename(words[0]).lstrip("-") if words[0] else short
    if program.rstrip("0123456789.") not in RUNNERS:
        return program[:NAME_CHARS] or short
    rest = words[1:]
    if rest[:1] == ["-m"] and len(rest) > 1:
        return f"{program} {rest[1]}"[:NAME_CHARS]
    if rest and rest[0] and not rest[0].startswith("-") and "/" in rest[0]:
        return f"{program} {os.path.basename(rest[0])}"[:NAME_CHARS]
    return program[:NAME_CHARS]


def boot_seconds() -> float | None:
    clock = getattr(time, "CLOCK_BOOTTIME", None)
    return None if clock is None else time.clock_gettime(clock)


def read(proc: Path = PROC, now: float | None = None) -> list[dict[str, Any]] | None:
    """Um item por processo visível, ou None se este sistema não tem /proc."""
    try:
        ticks, page = os.sysconf("SC_CLK_TCK"), os.sysconf("SC_PAGE_SIZE")
        folders = [item for item in proc.iterdir() if item.name.isdecimal()]
    except (AttributeError, OSError, ValueError):
        return None
    now = boot_seconds() if now is None else now
    found = []
    for folder in folders:
        try:
            text = (folder / "stat").read_text(encoding="utf-8", errors="replace")
            pages = int((folder / "statm").read_text(encoding="ascii").split()[1])
            head, _, tail = text.rpartition(")")  # o nome pode ter espaço e parêntese
            rest = tail.split()
            cpu = (int(rest[11]) + int(rest[12])) / ticks
            started = int(rest[19]) / ticks
        except (OSError, ValueError, IndexError):
            continue  # terminou entre a lista e a leitura, ou é de outro usuário
        found.append(
            {
                "pid": int(folder.name),
                "name": _name(folder, head.partition("(")[2]),
                "memory_mb": round(pages * page / (1024 * 1024), 1),
                "cpu_seconds": cpu,
                "seconds": None if now is None else max(0, int(now - started)),
            }
        )
    return found


def usage(
    before: list[dict[str, Any]], after: list[dict[str, Any]], elapsed: float, cores: int
) -> tuple[dict[int, float], float]:
    """(% por processo, % do total), de 0 a 100 do aparelho inteiro, entre duas leituras."""
    old = {(item["pid"], item["name"]): item["cpu_seconds"] for item in before}
    each = {}
    for item in after:
        spent = item["cpu_seconds"] - old.get((item["pid"], item["name"]), item["cpu_seconds"])
        each[item["pid"]] = min(100.0, max(0.0, 100 * spent / (elapsed * cores)))
    return each, min(100.0, sum(each.values()))
