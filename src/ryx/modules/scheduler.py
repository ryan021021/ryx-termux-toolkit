"""Agendador pela CLI: o que este nó anuncia, por que cada nó serve ou não, e rodar no melhor."""

from __future__ import annotations

import argparse
import json

from ryx.core.outcome import UserError, add_apply_flags
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context, ModuleSpec
from ryx.core.state import StateError
from ryx.core.text import printable
from ryx.network import dispatch, mesh_tasks
from ryx.network.errors import MeshError
from ryx.network.mesh_tasks import open_queue
from ryx.work import scheduler
from ryx.work.kinds import KINDS, MAX_LINE, TaskError, describe_args
from ryx.work.scheduler import Candidate
from ryx.work.taskqueue import FAILED

SPEC = ModuleSpec("scheduler", "escolhe em que nó rodar uma tarefa e explica a escolha")


def _node(ctx: Context) -> dispatch.Node:
    return dispatch.Node(ctx.paths, ctx.platform.is_termux, ctx.config.get("worker", "profile"))


def _facts(_args: argparse.Namespace, ctx: Context) -> int:
    facts = _node(ctx).look(open_queue(ctx.paths).open_count())
    for name, value in facts.as_dict().items():
        ctx.out(f"{name}: {'não medido' if value is None else value}")
    return 0


def _as_dict(candidate: Candidate) -> dict[str, object]:
    return {
        "node_id": candidate.node_id,
        "name": candidate.name,
        "local": candidate.local,
        "eligible": candidate.ok,
        "refusals": [reason.__dict__ for reason in candidate.verdict.refusals],
        "not_measured": list(candidate.verdict.unknown),
        "facts": candidate.facts.as_dict(),
    }


def _show(ctx: Context, found: list[Candidate], ranked: list[Candidate]) -> None:
    for place, candidate in enumerate(ranked, start=1):
        ctx.out(f"{place}. {candidate.name} ({candidate.node_id}) {scheduler.explain(candidate)}")
    for candidate in found:
        if not candidate.ok:
            ctx.out(f"-  {candidate.name} ({candidate.node_id}) {scheduler.explain(candidate)}")


def _explain(args: argparse.Namespace, ctx: Context) -> int:
    found = dispatch.survey(_node(ctx), args.kind, args.share)
    ranked = scheduler.rank(found)
    if args.json:
        payload = {
            "kind": args.kind,
            "chosen": ranked[0].node_id if ranked else None,
            "order": [candidate.node_id for candidate in ranked],
            "nodes": [_as_dict(candidate) for candidate in found],
        }
        ctx.out(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _show(ctx, found, ranked)
    return 0 if ranked else 1


def _run(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    node = _node(ctx)
    body = KINDS[args.kind].from_path(ctx.paths.config_dir, args.path)
    found = dispatch.survey(node, args.kind, args.share)
    ranked = scheduler.rank(found)
    if not ranked:
        _show(ctx, found, ranked)
        later = any(candidate.verdict.retry for candidate in found)
        hint = "; tente de novo mais tarde" if later else ""
        raise UserError(f"nenhum nó pode rodar {args.kind}{hint}")
    if not decision.execute:
        _show(ctx, found, ranked)
        ctx.out(
            f"[simulação] rodar {args.kind} ({describe_args(body)}) em {ranked[0].name} "
            f"({decision.reason})"
        )
        return 0
    outcome = dispatch.place(node, args.kind, body, ranked, args.priority)
    for reason in outcome.skipped:
        ctx.out(printable(f"pulou {reason}", MAX_LINE))
    record = outcome.record
    ctx.out(
        printable(
            f"{record['state']} em {outcome.chosen.name} ({outcome.chosen.node_id})", MAX_LINE
        )
    )
    ctx.out(printable(f"escolha: {scheduler.explain(outcome.chosen)}", MAX_LINE))
    if record.get("error"):
        ctx.out(printable(f"motivo: {record['error']}", MAX_LINE))
    for name, value in (record.get("result") or {}).items():
        ctx.out(printable(f"{name}: {value}", MAX_LINE))
    if record["state"] == mesh_tasks.PENDING:
        ctx.out("pendente: reenvie com ryx node sync --apply")
    return 1 if record["state"] in (FAILED, mesh_tasks.EXPIRED) else 0


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("scheduler", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("facts", help="mostra o que este nó mede e anuncia aos pares")
    explain = actions.add_parser("explain", help="diz em que nó a tarefa rodaria e por quê")
    run_parser = actions.add_parser("run", help="roda a tarefa no melhor nó")
    for sub in (explain, run_parser):
        sub.add_argument("kind", choices=dispatch.portable_kinds())
        sub.add_argument(
            "--share", action="store_true", help="deixa o conteúdo ir para um par autorizado"
        )
    explain.add_argument("--json", action="store_true", help="saída em JSON")
    run_parser.add_argument("path", help="arquivo da pasta de config deste nó")
    run_parser.add_argument(
        "--priority",
        choices=list(mesh_tasks.PRIORITIES),
        default="normal",
        help="ordem no reenvio, se ficar pendente",
    )
    add_apply_flags(run_parser)


_HANDLERS = {"facts": _facts, "explain": _explain, "run": _run}


def run(args: argparse.Namespace, ctx: Context) -> int:
    handler = _HANDLERS.get(args.action)
    if handler is None:
        raise UserError(f"ação desconhecida: {args.action}")
    try:
        return handler(args, ctx)
    except (MeshError, TaskError, StateError) as exc:
        raise UserError(str(exc)) from exc
