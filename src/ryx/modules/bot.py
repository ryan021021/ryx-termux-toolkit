"""Bot do Telegram para ver e mandar nos serviços do celular (ADR-0015). Desligado até o `setup`."""

from __future__ import annotations

import argparse
import getpass
import secrets
import sys

from ryx.locks import LockBusy, exclusive
from ryx.modules import UserError, add_apply_flags
from ryx.permissions import Risk, decide
from ryx.registry import Context, ModuleSpec

SPEC = ModuleSpec("bot", "bot do Telegram: ver o aparelho e mandar nos serviços, só para você")
SERVICE_HINT = "ryx server create bot --apply --yes --exec ryx bot run"


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("bot", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="diz se está configurado, sem abrir conexão")
    add_apply_flags(actions.add_parser("setup", help="guarda o token e reconhece você como dono"))
    actions.add_parser("run", help="atende até ser encerrado; feito para rodar como serviço")
    add_apply_flags(actions.add_parser("remove", help="apaga o token e o dono deste aparelho"))


def _setup(ctx: Context, args: argparse.Namespace) -> int:
    from ryx import bot
    from ryx.telegram import Telegram, TelegramError

    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] configurar o bot ({decision.reason}):")
        ctx.out("  - pedir o token do @BotFather, sem mostrar na tela")
        ctx.out("  - conversar com api.telegram.org para conferir o token e reconhecer você")
        ctx.out(f"  - guardar token e dono em {bot.secret_path(ctx.paths)}, só para o seu usuário")
        ctx.out("  o que o bot responder passa pelos servidores do Telegram")
        return 0
    if not sys.stdin.isatty():
        raise UserError("rode num terminal: o token é digitado aqui, nunca por argumento")
    token = getpass.getpass("token do @BotFather (não aparece): ").strip()
    try:
        api = Telegram(token)
        me = api.call("getMe")
        username = me.get("username") if isinstance(me, dict) else None
        if not isinstance(username, str) or not username.isascii() or not username.isidentifier():
            raise UserError("o Telegram não disse o nome do bot; nada foi gravado")
        code = secrets.token_urlsafe(12)
        ctx.out(f"abra em até 5 minutos e toque em Iniciar: https://t.me/{username}?start={code}")
        ctx.out(f"ou mande para @{username}: /start {code}")
        sys.stdout.flush()
        owner = bot.pair(api, code)
        bot.save(ctx.paths, token, owner, username)
        api.send(owner, "Pronto: só respondo a você.\n\n" + bot.HELP)
    except TelegramError as exc:
        raise UserError(str(exc)) from None
    ctx.logger.info("bot configurado")
    ctx.out(f"@{username} configurado; ainda não está no ar")
    ctx.out(f"para deixar como serviço: {SERVICE_HINT}")
    ctx.out("depois: ryx server start bot --apply --yes && ryx server enable bot --apply --yes")
    return 0


def _run(ctx: Context) -> int:
    from ryx import bot
    from ryx.panel_data import Service
    from ryx.telegram import Telegram

    saved = bot.load(ctx.paths)
    if saved is None:
        raise UserError("bot sem configuração; rode: ryx bot setup --apply --yes")
    try:
        with exclusive(ctx.paths.state_dir / "bot.lock"):
            ctx.out(f"@{saved['username']} atendendo; Ctrl-C encerra")
            sys.stdout.flush()
            bot.Bot(Telegram(saved["token"]), saved["owner"], Service(ctx), ctx.logger).run()
    except LockBusy:
        raise UserError("já há um bot rodando neste aparelho") from None
    return 0


def run(args: argparse.Namespace, ctx: Context) -> int:
    from ryx import bot

    if args.action == "setup":
        return _setup(ctx, args)
    if args.action == "run":
        return _run(ctx)
    path = bot.secret_path(ctx.paths)
    if args.action == "status":
        saved = bot.load(ctx.paths)
        if saved is None:
            ctx.out("bot: não configurado; rode: ryx bot setup --apply --yes")
        else:
            ctx.out(f"bot: @{saved['username']}, com dono; não conferi com o Telegram")
            ctx.out("se está no ar: ryx server list")
        return 0
    if not path.exists():
        ctx.out("bot: nada a apagar")
        return 0
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] apagar {path} ({decision.reason})")
        return 0
    path.unlink()
    ctx.out("bot: token e dono apagados deste aparelho")
    ctx.out("bot que já esteja rodando continua até você parar o serviço")
    ctx.out("para o token deixar de valer em qualquer lugar, use /revoke no @BotFather")
    return 0
