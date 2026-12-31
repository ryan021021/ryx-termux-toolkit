"""Manutenção do servidor: espaço, limpeza, backup de todo dia e encerrar um processo (ADR-0024)."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.state import save_state
from ryx.host import files, processes
from ryx.host.backup import BackupError, create_backup, everyday, prune_backups
from ryx.host.services import ServiceInfo
from ryx.work.scheduler import Facts

DAY_S = 24 * 3600
RETRY_S = 3600
MIN_BATTERY = 40
BACKUP, UPDATE = "backup-diario", "atualizacao-diaria"
END_WAIT_S = 5.0
# Encerrar estes derruba o servidor inteiro ou a sessão de quem pediu.
KEEP_ALIVE = ("runsvdir", "runsv", "svlogd", "sshd", "sshd-session", "com.termux", "init", "zygote")


@dataclass(frozen=True)
class Place:
    id: str
    title: str
    path: Path
    clean: bool  # dá para refazer: a limpeza pode apagar


def places(paths: Paths, prefix: Path | None) -> list[Place]:
    found = [
        Place("arquivos", "Seus arquivos", paths.data_dir / "arquivos", False),
        Place("projetos", "Projetos", paths.home / "ryx-projetos", False),
        Place("git", "Baixados do Git", paths.home / "ryx-git", False),
        Place("apps", "Dados dos apps", paths.home / "ryx-apps", False),
        Place("agentes", "Agentes", paths.data_dir / "agentes", False),
        Place("backups", "Backups", paths.backup_dir, False),
        Place("pip", "Sobras de instalação do Python", paths.home / ".cache" / "pip", True),
        Place("npm", "Sobras de instalação do Node.js", paths.home / ".npm" / "_cacache", True),
    ]
    if prefix is not None:
        cache = prefix.parent.parent / "cache" / "apt" / "archives"
        found += [
            Place("registros", "Registros dos serviços", prefix / "var" / "log" / "sv", False),
            Place("pacotes", "Pacotes já instalados", cache, True),
        ]
    return found


def usage(paths: Paths, prefix: Path | None) -> list[dict[str, Any]]:
    found = []
    for place in places(paths, prefix):
        if place.path.is_dir() and not place.path.is_symlink():
            size = files.folder_size(place.path)
            found.append(
                {"id": place.id, "title": place.title, "bytes": size, "clean": place.clean}
            )
    return sorted(found, key=lambda item: -item["bytes"])


def clean(paths: Paths, prefix: Path | None, apply: bool) -> list[tuple[str, int]]:
    """Só o que se baixa de novo. Sem `apply`, diz quanto sairia."""
    found = []
    for place in places(paths, prefix):
        if not place.clean or place.path.is_symlink() or not place.path.is_dir():
            continue
        size = files.folder_size(place.path)
        if size == 0:
            continue
        if apply:
            for item in place.path.iterdir():
                if item.is_dir() and not item.is_symlink():
                    shutil.rmtree(item, ignore_errors=True)
                elif item.name != "lock":  # a trava do apt fica
                    with contextlib.suppress(OSError):
                        item.unlink()
            size -= files.folder_size(place.path)
        found.append((place.title, size))
    return found


# ---- backup de todo dia -------------------------------------------------------------------------


def nightly_path(paths: Paths, job: str = BACKUP) -> Path:
    return paths.state_dir / f"{job}.json"


def nightly(paths: Paths, job: str = BACKUP) -> dict[str, Any]:
    try:
        data = json.loads(nightly_path(paths, job).read_text(encoding="utf-8"))
        if (
            isinstance(data["on"], bool)
            and type(data["tried"]) is int
            and type(data["last"]) is int
        ):
            return data
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return {"on": False, "tried": 0, "last": 0}


def set_nightly(paths: Paths, on: bool, job: str = BACKUP) -> None:
    save_state(nightly_path(paths, job), {**nightly(paths, job), "on": on, "tried": 0})


def nightly_due(paths: Paths, facts: Facts, now: float, job: str = BACKUP) -> bool:
    """Um por dia, com o aparelho na tomada ou com bateria de sobra."""
    saved = nightly(paths, job)
    if not saved["on"] or now - saved["last"] < DAY_S or now - saved["tried"] < RETRY_S:
        return False
    level = facts.battery_percent
    return facts.charging is not False or level is None or level >= MIN_BATTERY


def run_nightly(paths: Paths, keep: int, facts: Facts, now: float) -> str | None:
    """Texto do que aconteceu, ou None se não era hora."""
    if not nightly_due(paths, facts, now):
        return None
    save_state(nightly_path(paths), {**nightly(paths), "tried": int(now)})
    try:
        made = create_backup(paths, everyday(paths))
        prune_backups(paths, keep)
    except (BackupError, OSError) as exc:
        return f"O backup do dia não deu certo: {exc}"
    save_state(nightly_path(paths), {**nightly(paths), "last": int(now)})
    return f"Backup do dia feito: {made.archive.name}."


def run_update(
    paths: Paths, facts: Facts, now: float, start: Callable[[], object]
) -> str | None:  # fmt: skip
    """Começa a atualização do dia. Fora da tomada não: bateria no fim estraga pacote pela metade.

    Ela roda à parte, porque demora, e anota sozinha como terminou.
    """
    if facts.charging is False or not nightly_due(paths, facts, now, UPDATE):
        return None
    saved = {**nightly(paths, UPDATE), "tried": int(now)}
    save_state(nightly_path(paths, UPDATE), saved)
    try:
        start()
    except OSError as exc:
        return f"A atualização do dia não deu certo: {exc.strerror or type(exc).__name__}"
    save_state(nightly_path(paths, UPDATE), {**saved, "last": int(now)})
    return "A atualização dos apps começou."


# ---- encerrar um processo -----------------------------------------------------------------------


def ancestors(pid: int) -> set[int]:
    found = set()
    while pid > 1 and pid not in found:
        found.add(pid)
        try:
            text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            pid = int(text.rpartition(")")[2].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return found


def target(pid: int, items: list[ServiceInfo]) -> dict[str, Any]:
    """O processo, se dá para encerrar por aqui, ou o motivo de não dar."""
    found = next((item for item in processes.read() or [] if item["pid"] == pid), None)
    if found is None:
        raise UserError("esse processo não existe mais, ou não é do Termux")
    if pid in ancestors(os.getpid()) or found["name"].split()[0].startswith(KEEP_ALIVE):
        raise UserError(f"{found['name']} segura o servidor; não encerro")
    for item in items:
        if item.pid == pid:
            raise UserError(
                f"{item.name} é um serviço e voltaria; use: ryx server stop {item.name}"
            )
    return found


def end(pid: int, started: int | None, kill: Callable[[int, int], None] = os.kill) -> bool:
    """Pede para sair e só força se não sair. O número pode ser reaproveitado: confere o início."""

    def same() -> bool:
        item = next((x for x in processes.read() or [] if x["pid"] == pid), None)
        if item is None or item["seconds"] is None or started is None:
            return item is not None
        return item["seconds"] >= started

    for number in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        if not same():
            return True
        try:
            kill(pid, number)
        except ProcessLookupError:
            return True
        except OSError as exc:
            raise UserError(f"o sistema não deixou encerrar: {exc.strerror}") from exc
        limit = time.monotonic() + END_WAIT_S
        while time.monotonic() < limit:
            if not same():
                return True
            time.sleep(0.1)
    return not same()
