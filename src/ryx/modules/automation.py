"""Rotinas embutidas e fechadas: o ryx não executa comando arbitrário vindo de config.

Também cuida do início opcional no boot do Android (`ryx automation boot`).
"""

from __future__ import annotations

import argparse

from ryx.core.outcome import add_apply_flags
from ryx.core.registry import Context, ModuleSpec
from ryx.ops import routines
from ryx.ops.routines import ROUTINES, Budget

SPEC = ModuleSpec("automation", "Rotinas embutidas (doctor, backup-config, prune-backups)")


# Linhas sugeridas ao `crontab`, só para rotinas com enabled=true no orçamento.
CRON_SUGGESTIONS = {
    "backup-config": "0 3 * * * ryx automation run backup-config --apply",
    "prune-backups": "30 3 * * 0 ryx automation run prune-backups --apply --yes",
}


def _describe_budget(budget: Budget) -> str:
    state = "ligada" if budget.enabled else "desligada"
    confirm = "confirmação exigida" if budget.require_confirmation else "sem confirmação extra"
    tries = budget.max_attempts
    text = f"orçamento: {state}, {confirm}, tentativas {tries}, até {budget.max_runtime_seconds}s"
    if budget.cooldown_seconds:
        text += f", pausa de {budget.cooldown_seconds}s"
    if budget.require_charging:
        text += ", só na tomada"
    return text


def _list(ctx: Context) -> int:
    for routine in ROUTINES.values():
        budget = _describe_budget(routine.budget)
        ctx.out(f"{routine.name} [{routine.risk.value}]: {routine.summary} ({budget})")
    return 0


def _crontab(ctx: Context) -> int:
    ctx.out("# Sugestão (o ryx não instala cron sozinho). Cole com: crontab -e")
    for name, line in CRON_SUGGESTIONS.items():
        if ROUTINES[name].budget.enabled:
            ctx.out(line)
    return 0


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("automation", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    actions.add_parser("crontab")
    run_parser = actions.add_parser("run")
    run_parser.add_argument("name")
    add_apply_flags(run_parser)
    boot_parser = actions.add_parser("boot", help="roda a fila uma vez quando o Android liga")
    boot_actions = boot_parser.add_subparsers(dest="boot_action", required=True)
    boot_actions.add_parser("status")
    for name in ("install", "remove"):
        add_apply_flags(boot_actions.add_parser(name))


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action == "list":
        return _list(ctx)
    if args.action == "crontab":
        return _crontab(ctx)
    if args.action == "boot":
        return routines.on_boot(ctx, args)
    return routines.run_routine(ctx, args)
