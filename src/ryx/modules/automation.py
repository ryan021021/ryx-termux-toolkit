"""Rotinas embutidas e fechadas: o ryx não executa comando arbitrário vindo de config."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from typing import Any

from ryx.backup import BackupError, create_backup, prune_backups
from ryx.modules import UserError, add_apply_flags, report
from ryx.modules.diagnostics import run_checks as doctor_checks
from ryx.permissions import Risk, decide
from ryx.registry import Context, ModuleSpec

SPEC = ModuleSpec("automation", "Rotinas embutidas (doctor, backup-config, prune-backups)")


class BudgetError(UserError):
    """Orçamento de automação inválido: a mensagem diz o campo e o motivo."""


@dataclass(frozen=True)
class Budget:
    """Orçamento de uma automação (v2.1 §23). Todo campo é validado por `validate_budget`.

    Aplicados já: `enabled` (rotina desligada não roda) e `require_confirmation` (rotina reversível
    passa a exigir --yes). Declarados e validados, mas ainda não ligados ao runtime: `max_attempts`,
    `cooldown_seconds`, `max_runtime_seconds`, `allow_cellular_data`, `require_charging`. A fila
    (T108) usa limites próprios de cada tipo de tarefa e não lê este orçamento.
    """

    enabled: bool = False
    max_attempts: int = 1
    cooldown_seconds: int = 0
    max_runtime_seconds: int = 300
    allow_cellular_data: bool = False
    require_charging: bool = False
    require_confirmation: bool = True


# Limites inclusivos para cada campo numérico. Fora deles, o orçamento é recusado.
_INT_LIMITS: dict[str, tuple[int, int]] = {
    "max_attempts": (1, 5),
    "cooldown_seconds": (0, 86_400),
    "max_runtime_seconds": (1, 3_600),
}
_BOOL_FIELDS = tuple(f.name for f in fields(Budget) if f.type in (bool, "bool"))


def validate_budget(raw: Mapping[str, Any], routine: str = "?") -> Budget:
    """Valida um orçamento vindo de declaração.

    Chave desconhecida, tipo errado ou fora do limite é erro.
    """
    known = {f.name for f in fields(Budget)}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise BudgetError(f"{routine}: campo desconhecido no orçamento: {', '.join(unknown)}")
    values: dict[str, Any] = {}
    for name, value in raw.items():
        where = f"{routine}.{name}"
        if name in _BOOL_FIELDS:
            if not isinstance(value, bool):
                raise BudgetError(f"{where}: precisa ser true ou false")
        else:
            # bool é subclasse de int em Python; true/false não podem passar como número.
            if isinstance(value, bool) or not isinstance(value, int):
                raise BudgetError(f"{where}: precisa ser inteiro")
            low, high = _INT_LIMITS[name]
            if not low <= value <= high:
                raise BudgetError(f"{where}: use de {low} a {high}")
        values[name] = value
    return Budget(**values)


@dataclass(frozen=True)
class Routine:
    name: str
    summary: str
    risk: Risk
    run: Callable[[Context], int]
    budget: Budget = Budget()


def _doctor(ctx: Context) -> int:
    return report(ctx, doctor_checks(ctx))


def _backup_config(ctx: Context) -> int:
    try:
        result = create_backup(ctx.paths, [ctx.paths.config_dir, ctx.paths.state_file])
    except BackupError as exc:
        raise UserError(str(exc)) from exc
    ctx.out(f"backup criado: {result.archive} ({result.files} arquivo(s))")
    return 0


def _prune(ctx: Context) -> int:
    removed = prune_backups(ctx.paths, ctx.config.get("backup", "keep"))
    ctx.out(f"{len(removed)} backup(s) antigo(s) removido(s)")
    return 0


ROUTINES = {
    r.name: r
    for r in (
        Routine(
            "doctor",
            "diagnóstico do ambiente",
            Risk.READ,
            _doctor,
            validate_budget(
                {"enabled": True, "max_runtime_seconds": 60, "require_confirmation": False},
                "doctor",
            ),
        ),
        Routine(
            "backup-config",
            "backup da config e do estado do ryx",
            Risk.REVERSIBLE,
            _backup_config,
            validate_budget(
                {"enabled": True, "max_runtime_seconds": 120, "require_confirmation": False},
                "backup-config",
            ),
        ),
        Routine(
            "prune-backups",
            "apaga backups além de backup.keep",
            Risk.SENSITIVE,
            _prune,
            validate_budget({"enabled": True, "max_runtime_seconds": 60}, "prune-backups"),
        ),
    )
}

# Linhas sugeridas ao `crontab`, só para rotinas com enabled=true no orçamento.
CRON_SUGGESTIONS = {
    "backup-config": "0 3 * * * ryx automation run backup-config --apply",
    "prune-backups": "30 3 * * 0 ryx automation run prune-backups --apply --yes",
}


def _effective_risk(routine: Routine) -> Risk:
    """Confirmação exigida pelo orçamento sobe rotina reversível para o caminho sensível (--yes)."""
    if routine.budget.require_confirmation and routine.risk is Risk.REVERSIBLE:
        return Risk.SENSITIVE
    return routine.risk


def _describe_budget(budget: Budget) -> str:
    state = "ligada" if budget.enabled else "desligada"
    confirm = "confirmação exigida" if budget.require_confirmation else "sem confirmação extra"
    tries = budget.max_attempts
    return f"orçamento: {state}, {confirm}, tentativas {tries}, até {budget.max_runtime_seconds}s"


def _list(ctx: Context) -> int:
    for routine in ROUTINES.values():
        budget = _describe_budget(routine.budget)
        ctx.out(f"{routine.name} [{routine.risk.value}]: {routine.summary} ({budget})")
    return 0


def _run(ctx: Context, args: argparse.Namespace) -> int:
    routine = ROUTINES.get(args.name)
    if routine is None:
        raise UserError(f"rotina desconhecida: {args.name} (veja: ryx automation list)")
    if not routine.budget.enabled:
        raise UserError(f"rotina desligada no orçamento: {routine.name} (enabled=false)")
    decision = decide(_effective_risk(routine), args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] {routine.name}: {routine.summary} ({decision.reason})")
        return 0
    return routine.run(ctx)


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


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action == "list":
        return _list(ctx)
    if args.action == "crontab":
        return _crontab(ctx)
    return _run(ctx, args)
