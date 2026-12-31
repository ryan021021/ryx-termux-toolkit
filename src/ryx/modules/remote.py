"""O computador que controla o celular (ADR-0034): só abre o painel de lá, sem servidor aqui."""

from __future__ import annotations

import argparse
from types import ModuleType

from ryx.core.outcome import UserError
from ryx.core.registry import Context, ModuleSpec

SPEC = ModuleSpec("remote", "no computador, abre o painel dos seus celulares por túnel SSH")


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("remote", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("window", help="janela com os seus celulares, para juntar e abrir")
    actions.add_parser("list", help="celulares que este computador pode chamar")
    opening = actions.add_parser("open", help="abre o painel de um celular")
    opening.add_argument("phone", nargs="?", metavar="NOME", help="nome ou id; com um só, dispense")


def run(args: argparse.Namespace, ctx: Context) -> int:
    from ryx.desktop import remote
    from ryx.network.errors import MeshError

    try:
        return _run(args, ctx, remote)
    except MeshError as exc:
        raise UserError(str(exc)) from exc


def _run(args: argparse.Namespace, ctx: Context, remote: ModuleType) -> int:
    if args.action == "window":
        try:
            from ryx.desktop import remote_window
        except ImportError as exc:
            raise UserError("este Python não tem janela (tkinter); use: ryx remote open") from exc
        remote_window.run(ctx)
        return 0
    if args.action == "open":
        remote.visit(ctx.paths, remote.pick(ctx.paths, args.phone), ctx.out)
        return 0
    found = remote.phones(ctx.paths)
    for peer_id, peer in found.items():
        ctx.out(f"{peer['name']} ({peer_id})")
    if not found:
        ctx.out("nenhum celular ainda; junte um com: ryx node enter")
    return 0
