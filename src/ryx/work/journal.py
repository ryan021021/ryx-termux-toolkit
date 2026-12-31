"""Diário do servidor: o que aconteceu e as medidas ao longo do tempo (ADR-0024).

Dois arquivos em que cada linha é um JSON. Acrescentar uma linha gasta menos o armazenamento do
celular do que regravar tudo, e uma linha estragada por queda de energia não perde as outras.
Os dois têm tamanho máximo.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

from ryx.core.locks import LockBusy, exclusive
from ryx.core.logger import redact
from ryx.core.paths import Paths
from ryx.core.text import printable

INFO, WARN, BAD = "info", "aviso", "grave"
LEVELS = (INFO, WARN, BAD)
MAX_EVENTS = 500
SAMPLE_S = 300
KEEP_S = 7 * 24 * 3600
MAX_SAMPLES = KEEP_S // SAMPLE_S
GAP_S = SAMPLE_S * 5 // 2  # sem medida por mais que isso, a guarda não estava rodando
MAX_LINE = 4000
FIELDS = ("battery", "charging", "temperature", "mem_free", "mem_total", "disk_free", "load",
          "running", "failing")  # fmt: skip


def events_path(paths: Paths) -> Path:
    return paths.state_dir / "acontecimentos.jsonl"


def samples_path(paths: Paths) -> Path:
    return paths.state_dir / "medidas.jsonl"


def _append(path: Path, item: dict[str, Any], keep: int) -> None:
    line = json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n"
    with exclusive(path.with_suffix(".lock"), 3.0):
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "r+b") as handle:
            # Queda no meio da última gravação: começa em linha nova para não emendar.
            size = handle.seek(0, os.SEEK_END)
            if size:
                handle.seek(size - 1)
                line = line if handle.read(1) == b"\n" else "\n" + line
            handle.seek(0, os.SEEK_END)
            handle.write(line.encode())
        if size > keep * 80:  # conta linhas só quando o arquivo já pode ter passado do teto
            _shrink(path, keep)


def _shrink(path: Path, keep: int) -> None:
    lines = path.read_bytes().splitlines(keepends=True)
    if len(lines) <= keep * 5 // 4:
        return
    fd, draft = tempfile.mkstemp(dir=path.parent, prefix=".diario-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.writelines(lines[-keep:])
        os.replace(draft, path)
    except BaseException:
        Path(draft).unlink(missing_ok=True)
        raise


def _read(path: Path, keep: int) -> list[dict[str, Any]]:
    try:
        lines = path.read_bytes().splitlines()[-keep * 5 // 4 :]
    except OSError:
        return []
    found = []
    for line in lines[-keep:]:
        with contextlib.suppress(ValueError, RecursionError):
            item = json.loads(line[: MAX_LINE * 2])
            if isinstance(item, dict) and type(item.get("at")) is int:
                found.append(item)
    return found


# ---- acontecimentos -----------------------------------------------------------------------------


def note(
    paths: Paths, kind: str, level: str, text: str, service: str = "", at: float | None = None
) -> dict[str, Any]:
    """Escreve um acontecimento. Nunca derruba quem chamou: diário cheio não para o servidor."""
    item = {
        "at": int(time.time() if at is None else at),
        "kind": kind,
        "level": level if level in LEVELS else INFO,
        "text": redact(printable(text, 500)),
        "service": service,
    }
    with contextlib.suppress(OSError, LockBusy):
        paths.state_dir.mkdir(parents=True, exist_ok=True)
        _append(events_path(paths), item, MAX_EVENTS)
    return item


def events(paths: Paths, limit: int = 100) -> list[dict[str, Any]]:
    """Os mais novos primeiro."""
    good = [
        item
        for item in _read(events_path(paths), MAX_EVENTS)
        if all(isinstance(item.get(key), str) for key in ("kind", "level", "text", "service"))
    ]
    return good[::-1][:limit]


# ---- medidas ------------------------------------------------------------------------------------


def sample(paths: Paths, values: dict[str, Any], at: float | None = None) -> None:
    """Uma medida a cada cinco minutos. O que não deu para medir vai como `null`."""
    row = {"at": int(time.time() if at is None else at)}
    row |= {key: values.get(key) for key in FIELDS}
    with contextlib.suppress(OSError, LockBusy):
        paths.state_dir.mkdir(parents=True, exist_ok=True)
        _append(samples_path(paths), row, MAX_SAMPLES)


def samples(paths: Paths, hours: int = 24, now: float | None = None) -> list[dict[str, Any]]:
    current = time.time() if now is None else now
    since = current - hours * 3600
    found = []
    for item in _read(samples_path(paths), MAX_SAMPLES):
        if since <= item["at"] <= current:
            clean = {k: v for k, v in item.items() if k in FIELDS and _number(v)}
            found.append({"at": item["at"], **dict.fromkeys(FIELDS), **clean})
    return sorted(found, key=lambda item: item["at"])


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and value == value and abs(value) < 1e12


def uptime(rows: list[dict[str, Any]], now: float) -> dict[str, Any] | None:
    """Quanto do tempo a guarda estava viva, pelos buracos entre as medidas.

    É medida, não promessa: só conta a partir da primeira medida que existe.
    """
    if not rows:
        return None
    moments = [row["at"] for row in rows] + [int(now)]
    gaps = [
        {"from": before, "to": after, "seconds": after - before}
        for before, after in zip(moments, moments[1:], strict=False)
        if after - before > GAP_S
    ]
    total = max(1, moments[-1] - moments[0])
    lost = sum(gap["seconds"] - SAMPLE_S for gap in gaps)
    return {
        "since": moments[0],
        "percent": round(100 * (total - lost) / total, 1),
        "gaps": gaps[-20:],
    }
