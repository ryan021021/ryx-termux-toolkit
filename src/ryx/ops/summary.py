"""O resumo do servidor que o painel e `ryx server status` mostram."""

from __future__ import annotations

import os

from ryx.core.registry import Context
from ryx.host import boot, device, hosting, services


def overview(ctx: Context) -> dict[str, object]:
    """O servidor de relance, para o painel. O que não deu para medir sai como None."""
    port = ctx.config.get("server", "ssh_port")
    address, mobile_only = device.network()
    found: dict[str, object] = {
        "supported": ctx.platform.is_termux,
        "installed": False,
        "supervisor": None,
        "services": [],
        "uptime_s": device.uptime_s(),
        "load_percent": device.load_percent(),
        "cores": os.cpu_count(),
        "disk_total_mb": device.disk_total_mb(ctx.paths.home),
        "address": address,
        "mobile_only": mobile_only,
        "user": device.login_name(),
        "ssh_port": port,
        "boot": boot.starter(ctx.paths.home) is not None,
        "tip": None,
        "always": None,
    }
    if not ctx.platform.is_termux:
        return found
    unit = hosting.runit(ctx)
    found["installed"], found["tip"] = unit.installed, device.battery_tip()
    if unit.installed:
        items = unit.list()
        found["services"] = [{**item.as_dict(), "warnings": _warnings(item)} for item in items]
        found["supervisor"] = (
            any(item.state != services.UNKNOWN for item in items) if items else None
        )
    from ryx.ops import always

    found["always"] = always.overview(ctx, unit)
    return found


def _warnings(item: services.ServiceInfo) -> dict[str, str]:
    asked = {
        action: hosting.action_warning(item.name, action, item.enabled)
        for action in services.ACTIONS
    }
    return {action: text for action, text in asked.items() if text}
