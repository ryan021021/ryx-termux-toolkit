"""Painel local (ADR-0012), no navegador ou em tela cheia no terminal. Só existe enquanto aberto."""

from __future__ import annotations

import argparse
import os
import sys

from ryx.core.outcome import UserError
from ryx.core.registry import Context, ModuleSpec

SPEC = ModuleSpec("panel", "painel deste aparelho, no navegador (127.0.0.1) ou no terminal")


def _port(raw: str) -> int:
    if not raw.isascii() or not raw.isdecimal() or not (raw == "0" or 1024 <= int(raw) <= 65535):
        raise argparse.ArgumentTypeError("use uma porta de 1024 a 65535, ou 0 para uma livre")
    return int(raw)


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("panel", help=SPEC.summary)
    parser.add_argument(
        "--port", type=_port, default=0, metavar="N", help="porta (padrão: uma livre, sorteada)"
    )
    parser.add_argument(
        "--terminal", action="store_true", help="tela cheia aqui mesmo, sem abrir porta nenhuma"
    )
    parser.add_argument(
        "--app", action="store_true", help="porta e sessão fixas, para o app; use ryx app install"
    )


def _app(ctx: Context) -> int:
    from ryx.dashboard.panel import PanelServer
    from ryx.dashboard.panel_data import Service
    from ryx.network import panel_app

    port, session = panel_app.key(ctx.paths)
    service = Service(ctx)
    try:
        server = PanelServer(
            service,
            port,
            session=session,
            invited=lambda token: panel_app.redeem(ctx.paths, token),
            visits=ctx.paths,
        )
    except OSError as exc:
        raise UserError(f"não consegui abrir o app (porta {port}): {exc}") from exc
    with server:
        service.warm()
        ctx.out(f"app no ar em {server.origin}; para entrar: ryx app open")
        sys.stdout.flush()
        server.serve_forever()
    return 0


def _terminal(ctx: Context) -> int:
    from ryx.dashboard.panel_data import Service
    from ryx.terminal import term
    from ryx.terminal.screen import Screen

    term.require(sys.stdin, sys.stdout, os.environ)
    service = Service(ctx)
    # Só no próprio celular o toque disputa com o teclado; por SSH quem digita é outro aparelho.
    here = ctx.platform.is_termux and not os.environ.get("SSH_CONNECTION")
    try:
        term.run(Screen(service, local_touch=here), sys.stdin, sys.stdout, os.environ)
    finally:
        service.close()
    return 0


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.terminal:
        return _terminal(ctx)
    if args.app:
        return _app(ctx)
    # Importa aqui: o servidor HTTP só é carregado por quem abre o painel.
    from ryx.dashboard.panel import PanelServer
    from ryx.dashboard.panel_data import Service

    service = Service(ctx)
    try:
        server = PanelServer(service, args.port)
    except OSError as exc:
        raise UserError(f"não consegui abrir o painel (porta {args.port}): {exc}") from exc
    with server:
        service.warm()
        ctx.out("abra no navegador deste aparelho (o endereço vale para um acesso só):")
        ctx.out(f"  {server.entry_url}")
        ctx.out("Ctrl-C desliga o painel")
        sys.stdout.flush()
        server.serve_forever()
    return 0
