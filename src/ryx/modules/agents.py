"""Agentes de IA que rodam sozinhos neste aparelho, sem depender de outro computador ligado."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from typing import Any

from ryx import agents
from ryx.locks import LockBusy, exclusive
from ryx.logger import redact
from ryx.modules import UserError, add_apply_flags, ai, server
from ryx.permissions import Risk, decide
from ryx.registry import Context, ModuleSpec
from ryx.text import printable

SPEC = ModuleSpec("agents", "Agentes de IA que trabalham sozinhos, na hora marcada")
YES_NO = ("sim", "nao")


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("agents", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="os seus agentes e quando cada um roda")
    actions.add_parser("tools", help="programas de IA instalados e como instalar os outros")
    create = actions.add_parser("create", help="cria um agente")
    create.add_argument("name")
    create.add_argument("--brain", required=True, choices=agents.BRAINS, help="quem responde")
    create.add_argument("--every", type=int, required=True, metavar="MIN", help="minutos")
    create.add_argument("--template", default="", choices=("", *agents.TEMPLATES), metavar="ID")
    create.add_argument("--task", default="", help="o pedido, se não usar um modelo pronto")
    create.add_argument("--daily", type=int, default=0, help="teto de rodadas por dia")
    create.add_argument("--measures", action="store_true", help="leva as medidas do aparelho")
    create.add_argument("--telegram", choices=YES_NO, default="nao", help="manda no seu Telegram")
    create.add_argument(
        "--allow",
        choices=YES_NO,
        default="nao",
        help="libera sair do aparelho (colab, claude, grok) ou rodar modelo aqui (llama)",
    )
    add_apply_flags(create)
    texts = {
        "once": "roda um agente agora",
        "pause": "deixa de rodar na hora marcada",
        "resume": "volta a rodar na hora marcada",
        "remove": "apaga o agente e as respostas dele",
    }
    for name, text in texts.items():
        item = actions.add_parser(name, help=text)
        item.add_argument("name")
        add_apply_flags(item)
    show = actions.add_parser("show", help="o pedido e as últimas respostas")
    show.add_argument("name")
    actions.add_parser("run", help="fica rodando os agentes; feito para ser serviço")
    add_apply_flags(actions.add_parser("serve", help="deixa os agentes no ar, como serviço"))


def _lines(text: str) -> list[str]:
    return [redact(printable(redact(line), 2000)) for line in text.splitlines()]


def _runner(ctx: Context) -> Any:
    """Junta modelo, medidas e Telegram num `run_one` pronto para usar."""
    from ryx import bot
    from ryx.panel_data import Service
    from ryx.telegram import Telegram

    service = Service(ctx)

    def answer(agent: dict[str, Any], text: str) -> str:
        fresh, flags = service.settings()  # config relida: teto e módulo valem na hora
        if not flags.get("ai", False):
            raise UserError("módulo ai desligado em modules.toml")
        history = [{"role": "user", "content": text}]
        share, heavy = agent["share"], agent["heavy"]
        found = ai.converse(fresh, agent["brain"], history, os.environ, share, heavy, agents.SYSTEM)
        return found.text.strip()

    def deliver(agent: dict[str, Any], text: str) -> None:
        saved = bot.load(ctx.paths)
        if saved is None:
            raise UserError("Telegram não configurado")
        Telegram(saved["token"]).send(saved["owner"], f"{agent['name']}\n\n{text}")

    def measures() -> str:
        return agents.measures_text(service.snapshot())

    def work(name: str, forced: bool = False) -> tuple[bool, str] | None:
        return agents.run_one(ctx.paths, name, answer, measures, deliver, ctx.logger, forced)

    return work


def _list(ctx: Context) -> int:
    found = agents.overview(ctx.paths)
    if not found:
        ctx.out("nenhum agente; veja os modelos prontos em: ryx agents create --help")
        for key, (name, about, _task, _measures) in agents.TEMPLATES.items():
            ctx.out(f"  {key}: {name}. {about}")
    for item in found:
        state = f"próxima {item['next_run']}" if item["enabled"] else "pausado"
        ctx.out(
            f"{item['name']}: {item['brain']}, a cada {item['every']} min, {state}, "
            f"{item['today']} de {item['daily']} hoje"
        )
    return 0


def _tools(ctx: Context) -> int:
    for item in agents.tools(shutil.which):
        state = "instalado" if item["found"] else f"instalar: {item['install']}"
        ctx.out(f"{item['name']} ({item['command']}): {state}")
    return 0


def _create(ctx: Context, args: argparse.Namespace) -> int:
    from ryx import bot

    agent = agents.make(
        args.name,
        args.brain,
        args.every,
        template=args.template,
        task=args.task,
        share=args.allow == "sim" and args.brain != "llama",
        heavy=args.allow == "sim" and args.brain == "llama",
        telegram=args.telegram == "sim",
        measures=True if args.measures else None,
        daily=args.daily,
    )
    agents.refuse_new(ctx.paths, args.name)
    if agent["telegram"] and bot.load(ctx.paths) is None:
        raise UserError("para mandar no Telegram, configure antes: ryx bot setup --apply --yes")
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] criar o agente {args.name} ({decision.reason}):")
        ctx.out(f"  quem responde: {args.brain}")
        ctx.out(f"  roda a cada {agent['every']} min, no máximo {agent['daily']} vezes por dia")
        ctx.out(f"  pedido: {printable(agent['task'], 400)}")
        if agent["measures"]:
            ctx.out("  leva junto bateria, memória, disco e os nomes dos serviços")
        if agent["share"]:
            ctx.out("  tudo isso sai do aparelho a cada rodada, e pode custar na sua conta")
        ctx.out("  a resposta é só texto: o agente não executa nada")
        return 0
    agents.add(ctx.paths, agent)
    ctx.logger.info("agente %s criado", args.name)
    ctx.out(f"{args.name}: criado")
    ctx.out("os agentes só rodam com o serviço no ar: ryx agents serve --apply --yes")
    return 0


def _show(ctx: Context, name: str) -> int:
    agent = agents.get(ctx.paths, name)
    ctx.out(f"{name}: {agent['brain']}, a cada {agent['every']} min")
    ctx.out(f"pedido: {printable(agent['task'], agents.MAX_TASK_CHARS)}")
    if not agent["history"]:
        ctx.out("ainda não rodou")
    for item in agent["history"]:
        ctx.out("")
        ctx.out(f"{item.get('at')} {'respondeu' if item.get('ok') else 'falhou'}")
        for line in _lines(str(item.get("text"))):
            ctx.out(f"  {line}")
    return 0


def _once(ctx: Context, args: argparse.Namespace) -> int:
    agent = agents.get(ctx.paths, args.name)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        where = "sai do aparelho" if agent["share"] else "fica no aparelho"
        ctx.out(f"[simulação] rodar {args.name} agora com {agent['brain']}: o pedido {where}")
        ctx.out(f"  conta no teto do dia, que é {agent['daily']} ({decision.reason})")
        return 0
    found = _runner(ctx)(args.name, True)
    if found is None:
        raise UserError("o agente foi apagado antes de rodar")
    ok, text = found
    for line in _lines(text):
        ctx.out(line)
    return 0 if ok else 1


def _edit(ctx: Context, args: argparse.Namespace) -> int:
    agents.get(ctx.paths, args.name)
    words = {"pause": "pausar", "resume": "voltar a rodar", "remove": "apagar"}
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] {words[args.action]}: {args.name} ({decision.reason})")
        if args.action == "remove":
            ctx.out("  as respostas guardadas dele também saem; não dá para desfazer")
        return 0
    if args.action == "remove":
        agents.remove(ctx.paths, args.name)
    else:
        agents.switch(ctx.paths, args.name, args.action == "resume")
    done = {"pause": "pausado", "resume": "volta a rodar na hora marcada", "remove": "apagado"}
    ctx.out(f"{args.name}: {done[args.action]}")
    return 0


def _run(ctx: Context) -> int:
    try:
        with exclusive(ctx.paths.state_dir / "agentes-rodando.lock"):
            ctx.out("agentes no ar; Ctrl-C encerra")
            sys.stdout.flush()
            agents.loop(ctx.paths, _runner(ctx), ctx.logger)
    except LockBusy:
        raise UserError("os agentes já estão rodando neste aparelho") from None
    return 0


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action == "serve":
        notes = ["roda só os agentes que você criou, um por vez, e não executa nada"]
        command = server.own_command("agents", "run")
        home = ctx.paths.home
        server.host(ctx, agents.SERVICE, command, home, args.apply, args.yes, notes)
        return 0
    if args.action in ("pause", "resume", "remove"):
        return _edit(ctx, args)
    if args.action == "show":
        return _show(ctx, args.name)
    simple = {"list": _list, "tools": _tools, "run": _run}
    if args.action in simple:
        return simple[args.action](ctx)
    return {"create": _create, "once": _once}[args.action](ctx, args)
