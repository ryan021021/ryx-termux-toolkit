"""O que está rodando, lido de /proc. No Android só aparecem os processos do próprio Termux.

O argumento de um programa pode trazer senha: sai só o nome dele (e o do script, em `python x`).
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping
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
            parent = int(rest[1])
        except (OSError, ValueError, IndexError):
            continue  # terminou entre a lista e a leitura, ou é de outro usuário
        found.append(
            {
                "pid": int(folder.name),
                "parent": parent,
                "name": _name(folder, head.partition("(")[2]),
                "memory_mb": round(pages * page / (1024 * 1024), 1),
                "cpu_seconds": cpu,
                "seconds": None if now is None else max(0, int(now - started)),
            }
        )
    return found


def trees(found: list[dict[str, Any]], roots: Mapping[str, int]) -> dict[str, list[int]]:
    """Os pids de cada serviço: o programa e tudo o que ele abriu."""
    children: dict[int, list[int]] = {}
    for item in found:
        children.setdefault(item["parent"], []).append(item["pid"])
    alive = {item["pid"] for item in found}
    result = {}
    for name, root in roots.items():
        seen, todo = [], [root] if root in alive else []
        while todo:
            pid = todo.pop()
            if pid not in seen:
                seen.append(pid)
                todo += children.get(pid, [])
        result[name] = seen
    return result


def heaviest(found: list[dict[str, Any]], roots: Mapping[str, int]) -> str | None:
    """Quem mais ocupa memória, pelo nome do serviço se for um."""
    memory = {item["pid"]: item["memory_mb"] for item in found}
    totals = {name: sum(memory[p] for p in pids) for name, pids in trees(found, roots).items()}
    owned = {pid for pids in trees(found, roots).values() for pid in pids}
    for item in found:
        if item["pid"] not in owned:
            totals[item["name"]] = totals.get(item["name"], 0) + item["memory_mb"]
    if not any(totals.values()):
        return None
    name = max(totals, key=lambda key: totals[key])
    return f"{name}, com {round(totals[name])} MB"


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
