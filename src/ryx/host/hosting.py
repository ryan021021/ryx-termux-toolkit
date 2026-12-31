"""Os serviços da pessoa no ar: ligar, parar, criar, e o resumo do servidor."""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

import ryx
from ryx.core.outcome import UserError
from ryx.core.permissions import Risk, decide
from ryx.core.platform import run_status
from ryx.core.registry import Context
from ryx.host import services

STATE_TEXT = {
    services.RUNNING: "rodando",
    services.STOPPED: "parado",
    services.FAILING: "caindo e religando",
    services.UNKNOWN: "desconhecido",
}
DONE_TEXT = {
    "start": "ligado",
    "stop": "parado",
    "restart": "religado",
    "enable": "vai ligar junto com o supervisor",
    "disable": "não liga mais sozinho",
}


def runit(ctx: Context, status: services.Status = run_status) -> services.Runit:
    if not ctx.platform.is_termux or not ctx.platform.prefix:
        raise UserError("serviços só existem no Termux")
    return services.Runit(Path(ctx.platform.prefix), status)


def action_warning(name: str, action: str, enabled: bool) -> str | None:
    """O efeito que a pessoa pode não esperar."""
    if name == "sshd" and action in ("stop", "disable"):
        return "sem o sshd ninguém entra por SSH, nem os outros nós do mesh"
    if name == "sshd" and action == "restart":
        return "quem está conectado continua; conexão nova espera alguns segundos"
    if action == "stop" and enabled:
        return "ele volta quando o supervisor ligar de novo; para evitar, tire o 'liga sozinho'"
    return None


def act(ctx: Context, name: str, action: str, apply: bool, yes: bool) -> bool:
    """Usada pela CLI e pelo painel: a mesma conferência e o mesmo `decide`. True se gravou."""
    unit = runit(ctx)
    unit.require()
    before = unit.info(name)
    warning = action_warning(name, action, before.enabled)
    decision = decide(Risk.SENSITIVE, apply, yes)
    if not decision.execute:
        ctx.out(f"[simulação] {action} {name}, hoje {STATE_TEXT[before.state]} ({decision.reason})")
        if warning:
            ctx.out(f"atenção: {warning}")
        return False
    after = unit.act(name, action)
    ctx.logger.info("serviço %s: %s", name, action)
    now = f" (agora {STATE_TEXT[after.state]})" if action in ("enable", "disable") else ""
    ctx.out(f"{name}: {DONE_TEXT[action]}{now}")
    if warning:
        ctx.out(f"atenção: {warning}")
    return True


def host(
    ctx: Context,
    name: str,
    command: list[str],
    folder: Path,
    apply: bool,
    yes: bool,
    notes: list[str],
) -> bool:
    """Cadastra se faltar, liga e deixa ligando sozinho. Para os comandos escritos no ryx.

    True se ficou no ar. Serviço com esse nome que o ryx não criou não é tocado.
    """
    unit = runit(ctx)
    unit.require()
    exists = name in unit.names()
    if exists and not unit.managed(name):
        raise UserError(f"já existe um serviço {name} que não é do ryx; não mexo nele")
    if exists:
        state = unit.info(name)
        if state.state == services.RUNNING and state.enabled:
            ctx.out(f"{name}: já está no ar e liga sozinho")
            return True
    else:
        command = unit.prepare(name, command, folder if folder.is_dir() else ctx.paths.home)
    decision = decide(Risk.SENSITIVE, apply, yes)
    if not decision.execute:
        ctx.out(f"[simulação] pôr {name} no ar ({decision.reason}):")
        if not exists:
            ctx.out(f"  programa: {shlex.join(command)}")
            ctx.out(f"  pasta: {folder}")
        ctx.out("  sobe agora, volta sozinho se cair e liga junto com o supervisor")
        for note in notes:
            ctx.out(f"  {note}")
        return False
    if not exists:
        unit.create(name, command, folder)
    unit.act(name, "start")
    unit.act(name, "enable")
    ctx.logger.info("serviço %s no ar", name)
    ctx.out(f"{name}: no ar, e volta sozinho se cair")
    return True


def own_command(*args: str) -> list[str]:
    """Este mesmo ryx, para rodar como serviço: o do PATH pode ser de outra versão."""
    source = str(Path(ryx.__file__).resolve().parents[1])
    kept = [f"{key}={os.environ[key]}" for key in ("RYX_HOME",) if os.environ.get(key)]
    return ["env", f"PYTHONPATH={source}", *kept, sys.executable, "-P", "-m", "ryx", *args]
