"""Painel local no navegador (ADR-0012). Só existe enquanto o comando está aberto no terminal."""

from __future__ import annotations

import argparse
import sys

from ryx.modules import UserError
from ryx.registry import Context, ModuleSpec

SPEC = ModuleSpec("panel", "painel local no navegador, só neste aparelho (127.0.0.1)")


def _port(raw: str) -> int:
    if not raw.isascii() or not raw.isdecimal() or not (raw == "0" or 1024 <= int(raw) <= 65535):
        raise argparse.ArgumentTypeError("use uma porta de 1024 a 65535, ou 0 para uma livre")
    return int(raw)


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("panel", help=SPEC.summary)
    parser.add_argument(
        "--port", type=_port, default=0, metavar="N", help="porta (padrão: uma livre, sorteada)"
    )


def run(args: argparse.Namespace, ctx: Context) -> int:
    # Importa aqui: o servidor HTTP só é carregado por quem abre o painel.
    from ryx.panel import PanelServer
    from ryx.panel_data import Service

    try:
        server = PanelServer(Service(ctx), args.port)
    except OSError as exc:
        raise UserError(f"não consegui abrir o painel (porta {args.port}): {exc}") from exc
    with server:
        ctx.out("abra no navegador deste aparelho (o endereço vale para um acesso só):")
        ctx.out(f"  {server.entry_url}")
        ctx.out("Ctrl-C desliga o painel")
        sys.stdout.flush()
        server.serve_forever()
    return 0
