"""`ryx backup`: salvar, conferir, restaurar e podar. Sempre ligado: não aparece em modules.toml."""

from __future__ import annotations

import argparse
import os
from collections.abc import Callable
from pathlib import Path

from ryx.core.outcome import UserError, add_apply_flags
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context
from ryx.host.backup import (
    LEFT_OUT,
    anything,
    create_backup,
    everyday,
    list_backups,
    prune_backups,
    restore_backup,
    verify_backup,
)


def _sources(ctx: Context, extra: list[str]) -> list[Path]:
    """Fontes padrão (podem não existir ainda) mais as pedidas com --path (essas têm de existir)."""
    explicit = [Path(p) for p in extra]
    missing = [str(p) for p in explicit if not os.path.lexists(p)]
    if missing:
        raise UserError("--path não existe: " + ", ".join(missing))
    return [*everyday(ctx.paths), *explicit]


def _list(_args: argparse.Namespace, ctx: Context) -> int:
    for archive in list_backups(ctx.paths):
        ctx.out(archive.name)
    return 0


def _verify(args: argparse.Namespace, ctx: Context) -> int:
    problems = verify_backup(Path(args.archive))
    for problem in problems:
        ctx.out(f"problema: {problem}")
    ctx.out("íntegro" if not problems else f"{len(problems)} problema(s)")
    return 1 if problems else 0


def _create(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    sources = _sources(ctx, args.path)
    if not decision.execute:
        if not anything(ctx.paths, sources):
            raise UserError("ainda não há nada para salvar: crie um agente ou mude a config")
        there = [str(source) for source in sources if source.exists()]
        ctx.out(f"[simulação] backup de: {', '.join(there)} ({decision.reason})")
        ctx.out(LEFT_OUT)
        return 0
    result = create_backup(ctx.paths, sources)
    ctx.out(f"backup criado: {result.archive} ({result.files} arquivo(s))")
    for note in result.skipped:
        ctx.out(f"ignorado: {note}")
    ctx.out(LEFT_OUT)
    return 0


def _restore(args: argparse.Namespace, ctx: Context) -> int:
    risk = Risk.SENSITIVE if args.overwrite else Risk.REVERSIBLE
    decision = decide(risk, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] restaurar {args.archive} em {args.to} ({decision.reason})")
        return 0
    written = restore_backup(Path(args.archive), Path(args.to), overwrite=args.overwrite)
    ctx.out(f"{len(written)} arquivo(s) restaurado(s) em {args.to}")
    return 0


def _prune(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    keep = ctx.config.get("backup", "keep")
    if not decision.execute:
        ctx.out(f"[simulação] manter só os {keep} backups mais novos ({decision.reason})")
        return 0
    ctx.out(f"{len(prune_backups(ctx.paths, keep))} backup(s) removido(s)")
    return 0


ACTIONS: dict[str, Callable[[argparse.Namespace, Context], int]] = {
    "list": _list,
    "verify": _verify,
    "create": _create,
    "restore": _restore,
    "prune": _prune,
}


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    backup = subparsers.add_parser("backup", help="backup da config e dos agentes")
    actions = backup.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create")
    create.add_argument("--path", action="append", default=[], help="arquivo ou pasta extra")
    add_apply_flags(create)
    actions.add_parser("list")
    verify = actions.add_parser("verify")
    verify.add_argument("archive")
    restore = actions.add_parser("restore")
    restore.add_argument("archive")
    restore.add_argument("--to", required=True, help="pasta de destino (nunca grava fora dela)")
    restore.add_argument(
        "--overwrite", action="store_true", help="sobrescreve (exige --apply --yes)"
    )
    add_apply_flags(restore)
    add_apply_flags(actions.add_parser("prune"))


def run(args: argparse.Namespace, ctx: Context) -> int:
    return ACTIONS[args.action](args, ctx)
