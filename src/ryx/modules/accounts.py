"""Contas de IA da pessoa: login direto onde o provedor permite, chave própria no resto."""

from __future__ import annotations

import argparse
import getpass
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ryx.ai import accounts, providers, signin
from ryx.ai.accounts import Account
from ryx.ai.providers import ProviderError
from ryx.core.outcome import UserError, add_apply_flags
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context, ModuleSpec

SPEC = ModuleSpec("accounts", "contas de IA: login direto ou a sua chave, com teto por dia")
ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
LOGIN_TIMEOUT_S = 900
SHOWN_MODELS = 40


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("accounts", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="as suas contas, o modelo de cada uma e o uso de hoje")
    actions.add_parser("providers", help="serviços que dá para ligar e onde criar a chave")
    names = [name for name, door in accounts.DOORS.items() if door.shows_code]
    login = actions.add_parser(
        "login",
        help="entra na conta pelo site do provedor, ou abre o login do programa de IA",
        allow_abbrev=False,
    )
    login.add_argument(
        "service", choices=[*names, *(x for x, item in accounts.PROGRAMS.items() if item.login)]
    )
    login.add_argument("--name", default="", help="nome da conta aqui (padrão: o do serviço)")
    login.add_argument(
        "--limit",
        type=int,
        default=accounts.DEFAULT_LIMIT_USD,
        metavar="USD",
        help="teto de gasto sugerido para a chave nova (padrão: %(default)s)",
    )
    login.add_argument(
        "--code",
        action="store_true",
        help="codex: entra por código, quando o navegador está em outro aparelho",
    )
    add_apply_flags(login)
    launch = actions.add_parser("open", help="abre um programa de IA neste terminal")
    launch.add_argument("service", choices=list(accounts.PROGRAMS))
    connect = actions.add_parser(
        "connect", help="liga uma conta com a sua chave", allow_abbrev=False
    )
    connect.add_argument("provider", choices=list(accounts.PROVIDERS))
    connect.add_argument("--name", default="", help="nome da conta aqui (padrão: o do serviço)")
    connect.add_argument("--url", default="", help="só para 'outro': https://NOME/v1")
    connect.add_argument("--key-env", metavar="VAR", help="variável com a chave (padrão: pergunta)")
    connect.add_argument("--model", default="", help="padrão: o primeiro grátis, se houver")
    connect.add_argument("--max-tokens", type=int, default=accounts.DEFAULT_REPLY_TOKENS)
    connect.add_argument("--daily", type=int, default=accounts.DEFAULT_DAILY)
    add_apply_flags(connect)
    models = actions.add_parser("models", help="os modelos que a conta oferece, grátis primeiro")
    models.add_argument("name")
    models.add_argument("--find", default="", help="só os que têm este texto no nome")
    models.add_argument("--free", action="store_true", help="só os grátis")
    use = actions.add_parser("use", help="troca o modelo ou os tetos de uma conta")
    use.add_argument("name")
    use.add_argument("--model", default="")
    use.add_argument("--max-tokens", type=int, default=0)
    use.add_argument("--daily", type=int, default=0)
    add_apply_flags(use)
    remove = actions.add_parser("remove", help="apaga a conta e a chave deste aparelho")
    remove.add_argument("name")
    add_apply_flags(remove)


def _list(ctx: Context) -> int:
    found, used = accounts.load(ctx.paths), accounts.used_today(ctx.paths)
    if not found:
        ctx.out("nenhuma conta; veja os serviços em: ryx accounts providers")
    for account in found.values():
        where = "neste aparelho" if account.local else account.url
        ctx.out(
            f"{account.brain}: {account.model}, {where}, "
            f"{used.get(account.name, 0)} de {account.daily} hoje"
        )
        if accounts.expired(account, time.time()):
            ctx.out("  o login venceu: entre de novo pelo painel, em IA")
    ctx.out("programas com login próprio:")
    for command, item in accounts.PROGRAMS.items():
        words = {
            providers.UNAVAILABLE: "não instalado",
            providers.AUTHENTICATED: "conta ligada",
            providers.AUTHENTICATION_REQUIRED: f"falta entrar: ryx accounts login {command}",
        }
        state = signin.program_state(command)
        ctx.out(f"  {item.name}: {words.get(state, 'instalado; o login não dá para conferir')}")
    return 0


def _providers(ctx: Context) -> int:
    for item in accounts.PROVIDERS.values():
        ctx.out(f"{item.id}: {item.name}. {item.about}")
        if item.login:
            typed = accounts.DOORS[item.id].shows_code
            where = f"ryx accounts login {item.id}, ou o painel" if typed else "pelo painel, em IA"
            ctx.out(f"  login direto: {where}")
        if item.keys:
            ctx.out(f"  chave: {item.keys}")
    return 0


def _read_key(args: argparse.Namespace, env: Mapping[str, str], who: str) -> str:
    if args.key_env:
        if not ENV_NAME_RE.fullmatch(args.key_env):  # sem citar: pode ser a própria chave
            raise UserError("--key-env recebe o NOME de uma variável, não a chave")
        return env.get(args.key_env, "").strip()
    if not sys.stdin.isatty():
        raise UserError("rode num terminal, para digitar a chave, ou use --key-env VAR")
    return getpass.getpass(f"chave de {who} (não aparece): ").strip()


def _keep(ctx: Context, account: Account, found: list[dict[str, Any]]) -> int:
    accounts.save(ctx.paths, account)
    ctx.logger.info("conta %s ligada", account.name)
    ctx.out(f"{account.brain}: ligada, com o modelo {account.model}")
    if found:
        ctx.out(f"outros {len(found) - 1} modelos: ryx accounts models {account.name}")
    share = "" if account.local else " --share"
    ctx.out(f'experimente: ryx ai ask "oi" --adapter {account.brain}{share}')
    return 0


def _connect(ctx: Context, args: argparse.Namespace, env: Mapping[str, str]) -> int:
    found = accounts.PROVIDERS[args.provider]
    local = (args.url or found.url).startswith("http://")
    sizes = {"max_tokens": args.max_tokens, "daily": args.daily}
    test = accounts.draft(args.provider, args.name, args.url, "" if local else "x" * 8, **sizes)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] ligar {test.brain} em {test.url} ({decision.reason}):")
        ctx.out("  conferir a conta pedindo a lista de modelos, sem gerar nada")
        ctx.out(f"  guardar em {accounts.secret_path(ctx.paths)}, só para o seu usuário")
        ctx.out(f"  até {args.daily} perguntas por dia e {args.max_tokens} tokens por resposta")
        return 0
    key = "" if local and not args.key_env else _read_key(args, env, found.name)
    return _keep(ctx, *signin.pick(replace(test, key=key), args.model))


def _login(ctx: Context, args: argparse.Namespace) -> int:
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if args.service in accounts.PROGRAMS:
        item = accounts.PROGRAMS[args.service]
        path = shutil.which(args.service)
        if path is None:
            raise UserError(f"{item.name} não está instalado; veja: ryx agents tools")
        order = item.code if args.code and item.code else item.login
        if not decision.execute:
            ctx.out(f"[simulação] abrir o login do {item.name} ({decision.reason}):")
            ctx.out(f"  {args.service} {' '.join(order)}")
            ctx.out("  a conta fica com o programa: o ryx não vê nem guarda a credencial")
            return 0
        sys.stdout.flush()
        try:
            done = subprocess.run([path, *order], check=False, timeout=LOGIN_TIMEOUT_S)  # noqa: S603
        except subprocess.TimeoutExpired:
            raise UserError("o login passou de 15 minutos: entre de novo") from None
        except OSError as exc:
            raise UserError(f"não consegui abrir o {item.name} ({type(exc).__name__})") from exc
        good = done.returncode == 0
        ctx.out(f"{item.name}: {'login terminado' if good else 'o login não terminou'}")
        return 0 if good else 1
    found = accounts.PROVIDERS[args.service]
    accounts.draft(args.service, args.name, key="x" * 8)
    if not 1 <= args.limit <= 1000:
        raise UserError("--limit: de 1 a 1000 dólares")
    if not decision.execute:
        ctx.out(f"[simulação] entrar no {found.name} pelo site deles ({decision.reason}):")
        ctx.out("  você entra na sua conta lá e autoriza; a senha nunca passa por aqui")
        ctx.out(f"  teto de gasto sugerido para a chave: US$ {args.limit}, que você muda lá")
        ctx.out(f"  guardar a chave em {accounts.secret_path(ctx.paths)}, só para o seu usuário")
        return 0
    if not sys.stdin.isatty():
        raise UserError("rode num terminal, para colar o código, ou entre pelo painel, em Contas")
    login = accounts.start_login(args.service, limit_usd=args.limit)
    ctx.out("abra este endereço, entre na sua conta e autorize:")
    ctx.out(login.url)
    code = getpass.getpass("cole aqui o código que o site mostrar (não aparece): ")
    return _keep(ctx, signin.finish(ctx, login, code, args.name), [])


def _open(ctx: Context, args: argparse.Namespace) -> int:
    """O programa toma o terminal. A pasta de trabalho é a de quem chamou."""
    item, path = accounts.PROGRAMS[args.service], shutil.which(args.service)
    if path is None:
        raise UserError(f"{item.name} não está instalado; veja: ryx agents tools")
    if not sys.stdin.isatty():
        raise UserError(f"{item.name} precisa de um terminal")
    sys.stdout.flush()
    try:
        os.execv(path, [path])  # noqa: S606 — nome da lista fechada; o ryx sai da frente
    except OSError as exc:
        raise UserError(f"não consegui abrir o {item.name} ({type(exc).__name__})") from exc


def _models(ctx: Context, args: argparse.Namespace) -> int:
    try:
        found = signin.client(signin.ready(ctx, accounts.get(ctx.paths, args.name))).models()
    except ProviderError as exc:
        raise UserError(str(exc)) from exc
    wanted = [
        item
        for item in found
        if args.find.lower() in item["id"].lower() and (item["free"] or not args.free)
    ]
    for item in wanted[:SHOWN_MODELS]:
        price = {True: " grátis", False: " pago"}.get(item["free"], "")
        size = f", contexto {item['context']}" if item["context"] else ""
        ctx.out(f"{item['id']}{price}{size}")
    if len(wanted) > SHOWN_MODELS:
        ctx.out(f"mais {len(wanted) - SHOWN_MODELS}; afine com --find TEXTO")
    if not wanted:
        ctx.out("nenhum modelo com esse filtro")
    return 0


def _use(ctx: Context, args: argparse.Namespace) -> int:
    old = accounts.get(ctx.paths, args.name)
    new = replace(
        old,
        model=args.model or old.model,
        max_tokens=args.max_tokens or old.max_tokens,
        daily=args.daily or old.daily,
    )
    accounts.check(new)
    if new == old:
        raise UserError("diga o que muda: --model, --max-tokens ou --daily")
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] {old.brain}: {old.model} vira {new.model}, até {new.max_tokens} "
                f"tokens e {new.daily} perguntas por dia ({decision.reason})")  # fmt: skip
        return 0
    if new.model != old.model:
        try:
            signin.pick(signin.ready(ctx, new), new.model)
        except ProviderError as exc:
            raise UserError(str(exc)) from exc
    accounts.adjust(ctx.paths, new.name, new.model, new.max_tokens, new.daily)
    ctx.out(f"{new.brain}: agora com {new.model}, até {new.daily} perguntas por dia")
    return 0


def _remove(ctx: Context, args: argparse.Namespace) -> int:
    account = accounts.get(ctx.paths, args.name)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] apagar {account.brain} e a chave dela ({decision.reason})")
        ctx.out("  agente ou bot que usa essa conta para de responder")
        return 0
    accounts.remove(ctx.paths, account.name)
    ctx.out(f"{account.brain}: apagada deste aparelho")
    keys = accounts.PROVIDERS[account.provider].keys
    if keys:
        ctx.out(f"para a chave deixar de valer em qualquer lugar, revogue em {keys}")
    return 0


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action == "list":
        return _list(ctx)
    if args.action == "providers":
        return _providers(ctx)
    if args.action == "connect":
        return _connect(ctx, args, os.environ)
    handlers = {
        "login": _login,
        "open": _open,
        "models": _models,
        "use": _use,
        "remove": _remove,
    }
    return handlers[args.action](ctx, args)
