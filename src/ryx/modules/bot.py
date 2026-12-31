"""Bot do Telegram para ver e mandar nos serviços do celular (ADR-0015). Desligado até o `setup`."""

from __future__ import annotations

import argparse
import getpass
import os
import secrets
import sys
import threading
from typing import Any

from ryx.ai import accounts, brains
from ryx.core.locks import LockBusy, exclusive
from ryx.core.outcome import UserError, add_apply_flags
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context, ModuleSpec
from ryx.core.text import printable

SPEC = ModuleSpec("bot", "bots do Telegram: um de controle, só seu, e os de IA que você criar")
SERVICE_HINT = "ryx bot serve --apply --yes"


def _brain_name(text: str) -> str:
    return text if text == "off" else brains.argument(text)


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("bot", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="diz se está configurado, sem abrir conexão")
    add_apply_flags(actions.add_parser("setup", help="guarda o token e reconhece você como dono"))
    actions.add_parser("run", help="atende até ser encerrado; feito para rodar como serviço")
    add_apply_flags(actions.add_parser("remove", help="apaga o token e o dono deste aparelho"))
    add_apply_flags(actions.add_parser("serve", help="deixa o bot no ar, como serviço"))
    brain = actions.add_parser("brain", help="escolhe a IA que responde no Telegram")
    brain.add_argument("adapter", type=_brain_name, metavar="IA", help="quem responde; off desliga")
    brain.add_argument(
        "--allow",
        choices=("sim", "nao"),
        default="nao",
        help="libera a conversa sair do aparelho, ou o modelo rodar aqui",
    )
    brain.add_argument("--daily", type=int, default=100, help="teto de perguntas por dia")
    add_apply_flags(brain)
    actions.add_parser("list", help="os seus bots de IA, com o uso de hoje")
    actions.add_parser("styles", help="os jeitos prontos de um bot de IA")
    texts = {
        "add": "liga um bot de IA novo, com o token dele",
        "edit": "muda o jeito, a IA e os tetos de um bot de IA",
        "invite": "cria um convite de um dia para uma pessoa falar com o bot",
        "dismiss": "tira todos os convidados de um bot",
        "drop": "apaga um bot de IA e o token dele deste aparelho",
    }
    for name, text in texts.items():
        item = actions.add_parser(name, help=text)
        item.add_argument("name")
        if name == "edit":
            _shape(item)
        add_apply_flags(item)


def _shape(parser: argparse.ArgumentParser) -> None:
    from ryx.ai import personas

    parser.add_argument("--style", choices=list(personas.STYLES), help="o jeito dele")
    parser.add_argument("--text", help="instruções suas, somadas ao jeito")
    parser.add_argument("--file", help="texto da pasta dos agentes que ele usa como fonte")
    parser.add_argument("--brain", type=brains.argument, metavar="IA", help="quem responde")
    parser.add_argument("--reserve", type=_brain_name, metavar="IA", help="se falhar; off tira")
    parser.add_argument("--daily", type=int, help="teto de perguntas por dia, somando todos")
    parser.add_argument("--guest-daily", type=int, help="teto por dia de cada convidado")
    parser.add_argument("--power", choices=("sim", "nao"), help="atende ou fica parado")
    parser.add_argument(
        "--allow", choices=("sim", "nao"), default="nao",
        help="libera a conversa sair do aparelho, ou o modelo rodar aqui",
    )  # fmt: skip


def _setup(ctx: Context, args: argparse.Namespace) -> int:
    from ryx.ai import bot
    from ryx.ai.telegram import Telegram, TelegramError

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
    return 0


def _brain(ctx: Context, args: argparse.Namespace) -> int:
    from ryx.ai import bot

    path = bot.ai_path(ctx.paths)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if args.adapter == "off":
        if not decision.execute:
            ctx.out(f"[simulação] desligar a IA do bot ({decision.reason})")
            return 0
        path.unlink(missing_ok=True)
        ctx.out("bot: IA desligada; os comandos continuam")
        return 0
    here = brains.stays(ctx.paths, args.adapter)
    if args.adapter.startswith(accounts.PREFIX):
        accounts.get(ctx.paths, args.adapter)
    if args.allow != "sim":
        why = "roda modelo neste celular" if here else "manda a conversa para fora do aparelho"
        raise UserError(f"{args.adapter} {why}; libere com --allow sim")
    if not 1 <= args.daily <= bot.MAX_AI_DAILY:
        raise UserError(f"--daily: use de 1 a {bot.MAX_AI_DAILY}")
    if not decision.execute:
        ctx.out(f"[simulação] a IA {args.adapter} passa a responder no bot ({decision.reason}):")
        ctx.out("  só para você, só com texto; ela não vê o aparelho nem executa nada")
        ctx.out(f"  até {args.daily} perguntas por dia")
        if not here:
            ctx.out("  a conversa vai para esse serviço e pode custar na sua conta")
        return 0
    bot.save_ai(ctx.paths, args.adapter, not here, here, args.daily)
    ctx.out(f"bot: {args.adapter} responde as mensagens sem barra, a partir de agora")
    return 0


def _run(ctx: Context) -> int:
    from ryx.ai import bot, dialogue, duty, personas
    from ryx.ai.telegram import Telegram
    from ryx.dashboard import control_bot
    from ryx.dashboard.service import Service

    if bot.load(ctx.paths) is None and not personas.load(ctx.paths):
        raise UserError("nenhum bot configurado; rode: ryx bot setup --apply --yes")
    service = Service(ctx)

    def think(item: dict[str, Any], history: list[dict[str, str]], system: str) -> str:
        fresh, flags = service.settings()  # config relida: módulo desligado vale na hora
        if not flags.get("ai", False):
            raise UserError("módulo ai desligado em modules.toml")
        names = [name for name in (item["brain"], item["reserve"]) if name]
        found, _by = dialogue.first_answer(
            fresh, names, history, os.environ, item["share"], item["heavy"], system
        )
        return found.text

    def make(item: dict[str, Any]) -> personas.PersonaBot:
        return personas.PersonaBot(
            ctx.paths, item["name"], Telegram(item["token"]), think, knowledge, ctx.logger
        )

    def knowledge(name: str) -> str:
        return duty.read_file(ctx.paths, name, personas.KNOWLEDGE_BYTES)

    fleet, stop = personas.Fleet(ctx.paths, make, ctx.logger), threading.Event()

    def keep() -> None:
        while not stop.is_set():
            fleet.refresh()
            stop.wait(personas.RELOAD_S)

    try:
        with exclusive(ctx.paths.state_dir / "bot.lock"):
            ctx.out("bots atendendo; Ctrl-C encerra")
            sys.stdout.flush()
            threading.Thread(target=keep, daemon=True).start()
            try:
                while (saved := bot.load(ctx.paths)) is None:  # o de controle pode vir depois
                    stop.wait(personas.RELOAD_S)
                control_bot.Bot(Telegram(saved["token"]), saved["owner"], service, ctx.logger).run()
            finally:
                stop.set()
                fleet.stop()
    except LockBusy:
        raise UserError("já há um bot rodando neste aparelho") from None
    return 0


def _add(ctx: Context, args: argparse.Namespace) -> int:
    from ryx.ai import bot, personas
    from ryx.ai.telegram import TelegramError

    personas.refuse_new(ctx.paths, args.name)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] ligar o bot de IA {args.name} ({decision.reason}):")
        ctx.out("  - pedir o token do @BotFather, sem mostrar na tela")
        ctx.out("  - conversar com api.telegram.org para conferir o token e reconhecer você")
        ctx.out(f"  - guardar em {personas.path_of(ctx.paths)}, só para o seu usuário")
        ctx.out("  ele nasce parado e só conversa: não vê nem mexe no aparelho")
        return 0
    if not sys.stdin.isatty():
        raise UserError("rode num terminal, para digitar o token, ou ligue pelo painel, em Bots")
    token = getpass.getpass("token do @BotFather (não aparece): ").strip()
    try:
        api, username = personas.identify(token)
        code = secrets.token_urlsafe(12)
        ctx.out(f"abra em até 5 minutos e toque em Iniciar: https://t.me/{username}?start={code}")
        sys.stdout.flush()
        personas.add(ctx.paths, args.name, token, bot.pair(api, code), username)
    except TelegramError as exc:
        raise UserError(str(exc)) from None
    ctx.out(f"@{username} ligado como {args.name}; falta escolher quem responde:")
    ctx.out(f"  ryx bot edit {args.name} --brain IA --allow sim --power sim --apply --yes")
    return 0


def _edit(ctx: Context, args: argparse.Namespace) -> int:
    from ryx.ai import duty, personas

    old = personas.get(ctx.paths, args.name)
    asked = {
        "style": args.style, "text": args.text, "file": args.file, "brain": args.brain,
        "reserve": "" if args.reserve == "off" else args.reserve,
        "daily": args.daily, "guest_daily": args.guest_daily,
        "enabled": None if args.power is None else args.power == "sim",
    }  # fmt: skip
    changes = {key: value for key, value in asked.items() if value is not None}
    if not changes:
        raise UserError("diga o que muda, por exemplo: --brain, --style ou --power")
    new = {**old, **changes}
    used = [name for name in (new["brain"], new["reserve"]) if name]
    for name in used:
        if name.startswith(accounts.PREFIX):
            accounts.get(ctx.paths, name)
    outside = [name for name in used if not brains.stays(ctx.paths, name)]
    fresh = set(used) - {old["brain"], old["reserve"]}
    if fresh and args.allow != "sim":
        raise UserError("IA nova neste bot precisa da sua liberação: --allow sim")
    new["share"], new["heavy"] = bool(outside), len(outside) < len(used)
    changes |= {"share": new["share"], "heavy": new["heavy"]}
    if new["file"]:
        duty.read_file(ctx.paths, new["file"], personas.KNOWLEDGE_BYTES)
    personas.checked(new)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] o bot {args.name} fica assim ({decision.reason}):")
        _describe(ctx, new)
        return 0
    personas.configure(ctx.paths, args.name, changes)
    ctx.out(f"{args.name}: mudado; vale em até 15 segundos se os bots estiverem no ar")
    return 0


def _describe(ctx: Context, item: dict[str, Any]) -> None:
    from ryx.ai import personas

    style = personas.STYLES[item["style"]]
    ctx.out(f"  jeito: {style.name}. {style.about}")
    if item["text"]:
        ctx.out(f"  instruções: {printable(item['text'], 400)}")
    if item["file"]:
        ctx.out(f"  usa como fonte: {item['file']}")
    ctx.out(f"  quem responde: {brains.label(item['brain']) if item['brain'] else 'ninguém ainda'}")
    if item["reserve"]:
        ctx.out(f"  se falhar: {brains.label(item['reserve'])}")
    ctx.out(f"  até {item['daily']} perguntas por dia, {item['guest_daily']} por convidado")
    if item["share"]:
        ctx.out("  as conversas saem do aparelho e podem custar na sua conta")
    ctx.out(f"  {'atende' if item['enabled'] else 'fica parado'}")


def _personas(ctx: Context) -> int:
    from ryx.ai import personas

    found = personas.overview(ctx.paths)
    if not found:
        ctx.out("nenhum bot de IA; ligue um com: ryx bot add NOME --apply --yes")
    for item in found:
        who = brains.label(item["brain"]) if item["brain"] else "sem IA ainda"
        state = "atende" if item["enabled"] else "parado"
        ctx.out(
            f"{item['name']} (@{item['username']}): {item['style']}, {who}, {state}, "
            f"{item['today']} de {item['daily']} hoje, {len(item['guests'])} convidado(s)"
        )
    return 0


def _change(ctx: Context, args: argparse.Namespace) -> int:
    from ryx.ai import personas

    item = personas.get(ctx.paths, args.name)
    words = {
        "invite": "criar um convite de um dia para uma pessoa falar com",
        "dismiss": f"tirar {len(item['guests'])} convidado(s) e os convites abertos de",
        "drop": "apagar deste aparelho o bot, com o token e os convidados,",
    }
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] {words[args.action]} {args.name} ({decision.reason})")
        return 0
    if args.action == "invite":
        ctx.out("mande este endereço para uma pessoa; vale um dia e um uso:")
        ctx.out(personas.invite(ctx.paths, args.name))
    elif args.action == "dismiss":
        ctx.out(f"{args.name}: {personas.dismiss(ctx.paths, args.name, None)} convidado(s) a menos")
    else:
        personas.remove(ctx.paths, args.name)
        ctx.out(f"{args.name}: apagado deste aparelho")
        ctx.out("para o token deixar de valer em qualquer lugar, use /revoke no @BotFather")
    return 0


def run(args: argparse.Namespace, ctx: Context) -> int:
    from ryx.ai import bot, personas
    from ryx.host import hosting

    if args.action == "list":
        return _personas(ctx)
    if args.action == "styles":
        for key, item in personas.STYLES.items():
            ctx.out(f"{key}: {item.name}. {item.about}")
        return 0
    if args.action in ("add", "edit"):
        return {"add": _add, "edit": _edit}[args.action](ctx, args)
    if args.action in ("invite", "dismiss", "drop"):
        return _change(ctx, args)
    if args.action == "setup":
        return _setup(ctx, args)
    if args.action == "run":
        return _run(ctx)
    if args.action == "brain":
        return _brain(ctx, args)
    if args.action == "serve":
        if bot.load(ctx.paths) is None and not personas.load(ctx.paths):
            raise UserError("configure antes, num terminal: ryx bot setup --apply --yes")
        command, home = hosting.own_command("bot", "run"), ctx.paths.home
        hosting.host(
            ctx,
            "bot",
            command,
            home,
            args.apply,
            args.yes,
            ["só responde a você e a quem você convidar"],
        )
        return 0
    path = bot.secret_path(ctx.paths)
    if args.action == "status":
        saved = bot.load(ctx.paths)
        if saved is None:
            ctx.out("bot: não configurado; rode: ryx bot setup --apply --yes")
        else:
            ctx.out(f"bot: @{saved['username']}, com dono; não conferi com o Telegram")
            ctx.out("se está no ar: ryx server list")
        brain = bot.load_ai(ctx.paths)
        ctx.out(f"IA do bot: {brain['adapter'] if brain else 'desligada'}")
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
