"""Mede este nó para o agendador (ADR-0008). Só observa; o que não deu para medir fica None."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from ryx.core.capabilities import (
    BATTERY_COMMAND,
    READABLE,
    Status,
    Which,
    read_mem_available_mb,
    read_mem_total_mb,
)
from ryx.core.platform import run_status
from ryx.work.scheduler import Facts, percent, temperature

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


def read_windows() -> tuple[int | None, int | None, bool | None, int | None, bool | None]:
    """(memória livre, total, tem bateria?, nível, na tomada?) pela API do Windows, sem processo."""
    import ctypes

    class Memory(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong)
            for name in ("total", "free", "page_total", "page_free", "virtual_total",
                         "virtual_free", "extended")
        ]  # fmt: skip

    class Power(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ubyte) for name in ("line", "flag", "percent", "saver")] + [
            ("left", ctypes.c_ulong), ("full", ctypes.c_ulong)
        ]  # fmt: skip

    api = getattr(ctypes, "windll", None)
    if api is None:
        return None, None, None, None, None
    free = total = level = None
    mobile = charging = None
    memory = Memory(length=ctypes.sizeof(Memory))
    if api.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        free, total = memory.free // (1024 * 1024), memory.total // (1024 * 1024)
    power = Power()
    if api.kernel32.GetSystemPowerStatus(ctypes.byref(power)) and power.flag != 255:
        mobile = not power.flag & 128  # 128: sem bateria
        level = percent(power.percent) if mobile else None
        charging = {0: False, 1: True}.get(power.line)
    return free, total, mobile, level, charging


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
    free, total = read_mem_available_mb(meminfo), read_mem_total_mb(meminfo)
    if os.name == "nt" and meminfo == READABLE["proc.meminfo"]:
        free, total, mobile, level, charging = read_windows()
    elif is_termux:
        mobile = True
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
        mem_available_mb=free,
        disk_free_mb=disk,
        battery_percent=level,
        charging=charging,
        temperature_c=heat,
        open_tasks=open_tasks,
        mem_total_mb=total,
    )


def active_events(facts: Facts, failing: bool) -> set[str]:
    """O que está acontecendo agora, para os gatilhos. O que não foi medido não dispara."""
    found = set()
    level, heat = facts.battery_percent, facts.temperature_c
    if level is not None and level < 25 and facts.charging is False:
        found.add("bateria")
    if heat is not None and heat > 42:
        found.add("calor")
    if facts.disk_free_mb is not None and facts.disk_free_mb < 2048:
        found.add("disco")
    free, total = facts.mem_available_mb, facts.mem_total_mb
    if free is not None and total and free * 100 < total * 8:
        found.add("memoria")
    if failing:
        found.add("servico")
    return found
