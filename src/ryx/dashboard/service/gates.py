"""O que falta para cada recurso funcionar neste aparelho: cada porta diz se abre e por quê."""

from __future__ import annotations

import argparse
import shutil
import signal
from collections.abc import Callable, Mapping
from dataclasses import replace

from ryx.core import locks
from ryx.core.outcome import UserError
from ryx.core.registry import Context
from ryx.dashboard.service.readings import Section
from ryx.host import boot, hosting
from ryx.ops import routines


def _boot_gate(ctx: Context) -> tuple[bool, str]:
    """Pergunta à simulação de `ryx automation boot install`, que não grava nem abre processo."""
    args = argparse.Namespace(action="boot", boot_action="install", apply=False, yes=False)
    try:
        routines.on_boot(replace(ctx, out=lambda _line: None), args)
    except UserError as exc:
        return False, str(exc)
    return True, f"script do Termux:Boot: {boot.inspect(ctx.paths.home)}"


def packages_gate(ctx: Context) -> tuple[bool, str]:
    if ctx.platform.is_termux and shutil.which("pkg") is not None:
        return True, "comando pkg encontrado"
    return False, "só funciona no Termux, com o comando pkg"


def _server_gate(ctx: Context) -> tuple[bool, str]:
    try:
        hosting.runit(ctx).require()
    except UserError as exc:
        return False, str(exc)
    return True, "supervisor runit encontrado"


def _time_limit_gate(_ctx: Context) -> tuple[bool, str]:
    if hasattr(signal, "SIGALRM"):
        return True, "rotina que passa do tempo é interrompida"
    return False, "sem SIGALRM neste sistema: a rotina roda sem limite de tempo"


def _lock_gate(_ctx: Context) -> tuple[bool, str]:
    if locks.KERNEL_LOCK:
        return True, "a trava some junto com o processo que morrer"
    return False, "sem flock neste sistema: trava de processo morto precisa ser apagada à mão"


# (nome na tela, módulo dono, quem responde)
GATES: tuple[tuple[str, str | None, Callable[[Context], tuple[bool, str]]], ...] = (
    ("Rodar a fila ao ligar o aparelho", "automation", _boot_gate),
    ("Instalar pacotes", "packages", packages_gate),
    ("Manter serviços de pé", "server", _server_gate),
    ("Limite de tempo das rotinas", "automation", _time_limit_gate),
    ("Trava da fila à prova de queda", None, _lock_gate),
)


def read_gates(ctx: Context, flags: Mapping[str, bool]) -> Section:
    """O que este sistema libera ou bloqueia, pelas mesmas condições que os comandos conferem."""
    items = []
    for name, module, ask in GATES:
        enabled = module is None or flags.get(module, False)
        ok, detail = ask(ctx) if enabled else (None, f"módulo {module} desligado em modules.toml")
        items.append({"name": name, "enabled": enabled, "ok": ok, "detail": detail})
    return {"items": items}
