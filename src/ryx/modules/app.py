"""O painel como app: sempre no ar no celular, com ícone na tela inicial."""

from __future__ import annotations

import argparse
import shutil
import subprocess  # noqa: S404

from ryx.core.outcome import UserError, add_apply_flags
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context, ModuleSpec
from ryx.host import device, hosting
from ryx.network import panel_app

SPEC = ModuleSpec("app", "O painel como app no celular, sempre no ar")
ICON_HINT = "no Chrome: menu ⋮, Adicionar à tela inicial. O ícone abre direto no servidor"


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("app", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="diz se o app está no ar")
    add_apply_flags(actions.add_parser("install", help="deixa o painel no ar, como serviço"))
    opening = actions.add_parser("open", help="mostra o endereço para entrar, que vale uma vez")
    opening.add_argument("--browser", action="store_true", help="abre direto, sem mostrar")
    add_apply_flags(actions.add_parser("logout", help="tira todos os navegadores que entraram"))


def _up(ctx: Context) -> bool:
    found = panel_app.load(ctx.paths)
    return found is not None and device.port_open(found[0])


def _open(ctx: Context, browser: bool) -> int:
    if not _up(ctx):
        raise UserError("o app não está no ar; rode antes: ryx app install --apply --yes")
    if browser and shutil.which("termux-open-url") is None:
        raise UserError("abrir sozinho só funciona no Termux; use ryx app open, sem --browser")
    url = panel_app.invite(ctx.paths)
    if not browser:
        ctx.out("abra no navegador deste aparelho em até 10 minutos (vale para um acesso só):")
        ctx.out(f"  {url}")
        ctx.out(ICON_HINT)
        return 0
    try:
        command = ["termux-open-url", url]
        done = subprocess.run(  # noqa: S603
            command, stdin=subprocess.DEVNULL, capture_output=True, timeout=20, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise UserError("o Android não abriu o navegador; use: ryx app open") from exc
    if done.returncode != 0:
        raise UserError("o Android não abriu o navegador; use: ryx app open")
    ctx.out("pedi ao Android para abrir no navegador")
    ctx.out(ICON_HINT)
    return 0


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action == "open":
        return _open(ctx, args.browser)
    if args.action == "status":
        ctx.out("app: no ar" if _up(ctx) else "app: fora do ar; rode ryx app install")
        return 0
    if args.action == "install":
        notes = ["abre só neste aparelho, em 127.0.0.1", "só entra quem abrir com ryx app open"]
        command, home = hosting.own_command("panel", "--app"), ctx.paths.home
        if hosting.host(ctx, panel_app.SERVICE, command, home, args.apply, args.yes, notes):
            ctx.out("para entrar pela primeira vez: ryx app open")
        return 0
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] apagar a sessão do app ({decision.reason}); todos precisam entrar")
        return 0
    panel_app.forget(ctx.paths)
    ctx.out("sessão apagada; vale quando o app religar: ryx server restart painel --apply --yes")
    return 0
