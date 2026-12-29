"""Mede este nó para o agendador (ADR-0008). Só observa; o que não deu para medir fica None."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from ryx.capabilities import (
    BATTERY_COMMAND,
    READABLE,
    Status,
    Which,
    read_mem_available_mb,
    read_mem_total_mb,
)
from ryx.platform import run_status
from ryx.scheduler import Facts, percent, temperature

POWER_SUPPLY = Path("/sys/class/power_supply")


def read_battery(which: Which, status: Status) -> tuple[int | None, bool | None, float | None]:
    """(nível, na tomada?, temperatura) numa chamada só; o que não vier fica None."""
    result = status([BATTERY_COMMAND]) if which(BATTERY_COMMAND) else None
    try:
        data = json.loads(result[1]) if result is not None and result[0] == 0 else None
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        return None, None, None
    plugged = data.get("plugged")
    charging = plugged != "UNPLUGGED" if isinstance(plugged, str) and plugged else None
    return percent(data.get("percentage")), charging, temperature(data.get("temperature"))


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def read_supply(folder: Path) -> tuple[bool | None, int | None, bool | None]:
    """(tem bateria?, nível, na tomada?) pelo kernel do Linux. Sem a pasta, tudo desconhecido.

    Com duas baterias, o notebook gasta uma e deixa a outra parada: vale a que está gastando.
    """
    try:
        units = sorted(folder.iterdir())
    except OSError:
        return None, None, None
    found: tuple[bool | None, int | None, bool | None] = (False, None, None)
    for unit in units:
        # scope=Device é bateria de periférico (mouse, fone), não do computador.
        if _text(unit / "type") != "Battery" or _text(unit / "scope") == "Device":
            continue
        level, state = _text(unit / "capacity"), _text(unit / "status")
        charging = {"Discharging": False, "Charging": True, "Full": True, "Not charging": True}
        read = (True, percent(int(level)) if level.isdecimal() else None, charging.get(state))
        if read[2] is False:
            return read
        if not found[0]:
            found = read
    return found


def measure_facts(
    is_termux: bool,
    profile: str,
    folder: Path,
    open_tasks: int | None,
    which: Which = shutil.which,
    status: Status = run_status,
    meminfo: Path = READABLE["proc.meminfo"],
    supply: Path = POWER_SUPPLY,
) -> Facts:
    """Mede este nó agora, para o agendador. Bateria só no Termux; o resto não abre processo."""
    heat = None
    if is_termux:
        mobile: bool | None = True
        level, charging, heat = read_battery(which, status)
    else:
        mobile, level, charging = read_supply(supply)
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    try:
        disk = shutil.disk_usage(folder).free // (1024 * 1024)
    except OSError:
        disk = None
    return Facts(
        profile=profile,
        mobile=mobile,
        mem_available_mb=read_mem_available_mb(meminfo),
        disk_free_mb=disk,
        battery_percent=level,
        charging=charging,
        temperature_c=heat,
        open_tasks=open_tasks,
        mem_total_mb=read_mem_total_mb(meminfo),
    )
