"""Fila de tarefas limitadas pela CLI: submit, list, show, run, cancel.

Escritas são simulação sem --apply.
"""

from __future__ import annotations

import argparse

from ryx.core.outcome import UserError, add_apply_flags
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context, ModuleSpec
from ryx.core.text import printable
from ryx.work.taskqueue import FAILED, KINDS, MAX_LINE, TaskError, describe_args, open_queue

SPEC = ModuleSpec("tasks", "fila persistente de tarefas limitadas (checksum, validate-config)")


def _say(ctx: Context, line: str) -> None:
    """Erro, caminho e resultado podem ter vindo de outro nó, e a fila guarda o texto como veio."""
    ctx.out(printable(line, MAX_LINE))


def _submit(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    queue = open_queue(ctx.paths)
    if not decision.execute:
        # Valida sem gravar: argumento ruim aparece já na simulação.
        try:
            kind = KINDS[args.kind]
            kind.check_args(kind.from_path(queue.root, args.path))
        except TaskError as exc:
            raise UserError(str(exc)) from exc
        ctx.out(f"[simulação] enfileirar {args.kind} de {args.path} ({decision.reason})")
        return 0
    try:
        task = queue.submit(args.kind, KINDS[args.kind].from_path(queue.root, args.path))
    except TaskError as exc:
        raise UserError(str(exc)) from exc
    if task["state"] == FAILED:
        raise UserError(f"tarefa recusada: {printable(task['error'])}")
    ctx.out(f"tarefa {task['id']} enfileirada ({task['kind']}, {describe_args(task['args'])})")
    return 0


def _list(_args: argparse.Namespace, ctx: Context) -> int:
    tasks = open_queue(ctx.paths).list_tasks()
    if not tasks:
        _say(ctx, "nenhuma tarefa")
        return 0
    for task in tasks:
        detail = f" — {task['error']}" if task["error"] else ""
        tries = f"{task['attempts']}/{task['max_attempts']}"
        origin = f" do par {task['origin']['peer']}" if task.get("origin") else ""
        _say(ctx, f"{task['id']} {task['state']} {task['kind']} tentativas {tries}{origin}{detail}")
    return 0


def _show(args: argparse.Namespace, ctx: Context) -> int:
    try:
        task = open_queue(ctx.paths).get(args.id)
    except TaskError as exc:
        raise UserError(str(exc)) from exc
    _say(ctx, f"id: {task['id']}")
    _say(ctx, f"estado: {task['state']}")
    _say(ctx, f"tipo: {task['kind']} ({describe_args(task['args'])})")
    _say(ctx, f"tentativas: {task['attempts']}/{task['max_attempts']}")
    if task.get("origin"):
        _say(ctx, f"origem: par {task['origin']['peer']}")
    if task["error"]:
        _say(ctx, f"erro: {task['error']}")
    if task["result"]:
        for key, value in task["result"].items():
            _say(ctx, f"{key}: {value}")
    _say(ctx, "histórico:")
    for step in task["history"]:
        _say(ctx, f"  {step['at']} {step['from']} → {step['to']} ({step['why']})")
    return 0


def _run(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    queue = open_queue(ctx.paths)
    if not decision.execute:
        queued = [t["id"] for t in queue.list_tasks() if t["state"] == "QUEUED"]
        _say(ctx, f"[simulação] rodar {len(queued)} tarefa(s) na fila ({decision.reason})")
        return 0
    try:
        finished = queue.run_pending()
    except TaskError as exc:
        raise UserError(str(exc)) from exc
    for task in finished:
        _say(ctx, f"{task['id']} {task['state']} {task['kind']}")
    failed = [t for t in finished if t["state"] == FAILED]
    _say(ctx, f"{len(finished)} tarefa(s) processada(s), {len(failed)} falha(s)")
    return 1 if failed else 0


def _cancel(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    if not decision.execute:
        _say(ctx, f"[simulação] cancelar {args.id} ({decision.reason})")
        return 0
    try:
        task = open_queue(ctx.paths).cancel(args.id)
    except TaskError as exc:
        raise UserError(str(exc)) from exc
    _say(ctx, f"tarefa {task['id']} cancelada")
    return 0


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("tasks", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    submit = actions.add_parser("submit", help="enfileira uma tarefa embutida")
    submit.add_argument("kind", choices=sorted(KINDS))
    submit.add_argument("path", help="caminho relativo à pasta de config (ex.: config.toml)")
    add_apply_flags(submit)
    actions.add_parser("list", help="lista as tarefas e o estado de cada uma")
    show = actions.add_parser("show", help="mostra uma tarefa e o histórico de estados")
    show.add_argument("id")
    run_parser = actions.add_parser("run", help="recupera tarefas interrompidas e roda a fila")
    add_apply_flags(run_parser)
    cancel = actions.add_parser("cancel", help="cancela uma tarefa que ainda está na fila")
    cancel.add_argument("id")
    add_apply_flags(cancel)


_HANDLERS = {"submit": _submit, "list": _list, "show": _show, "run": _run, "cancel": _cancel}


def run(args: argparse.Namespace, ctx: Context) -> int:
    handler = _HANDLERS.get(args.action)
    if handler is None:
        raise UserError(f"ação desconhecida: {args.action}")
    return handler(args, ctx)
