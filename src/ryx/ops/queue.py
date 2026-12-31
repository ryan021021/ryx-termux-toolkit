"""Mexer na fila de tarefas a pedido da pessoa, pelo comando ou pelo painel."""

from __future__ import annotations

import argparse

from ryx.core.outcome import UserError
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context
from ryx.core.text import printable
from ryx.network.mesh_tasks import open_queue
from ryx.work.kinds import MAX_LINE, TaskError


def say(ctx: Context, line: str) -> None:
    """Erro, caminho e resultado podem ter vindo de outro nó, e a fila guarda o texto como veio."""
    ctx.out(printable(line, MAX_LINE))


def cancel(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    if not decision.execute:
        say(ctx, f"[simulação] cancelar {args.id} ({decision.reason})")
        return 0
    try:
        task = open_queue(ctx.paths).cancel(args.id)
    except TaskError as exc:
        raise UserError(str(exc)) from exc
    say(ctx, f"tarefa {task['id']} cancelada")
    return 0
