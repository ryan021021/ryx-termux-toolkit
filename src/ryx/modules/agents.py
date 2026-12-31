"""Agentes de IA que rodam sozinhos neste aparelho, sem depender de outro computador ligado."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from ryx.ai import accounts, agents, brains, duty, templates
from ryx.core.locks import LockBusy, exclusive
from ryx.core.logger import redact
from ryx.core.outcome import UserError, add_apply_flags
from ryx.core.paths import agent_files
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context, ModuleSpec
from ryx.core.text import printable
from ryx.host import hosting, services, web
from ryx.work import scheduler

SPEC = ModuleSpec("agents", "Agentes de IA que trabalham sozinhos, na hora marcada")
YES_NO = ("sim", "nao")
LOG_LINES = 80


def _shape(parser: argparse.ArgumentParser, needed: bool) -> None:
    """As opções que descrevem um agente, iguais em create, try e edit."""
    parser.add_argument(
        "--brain", required=needed, type=brains.argument, metavar="IA", help="quem responde"
    )
    parser.add_argument(
        "--reserve", type=brains.argument, metavar="IA", help="quem responde se a primeira falhar"
    )
    parser.add_argument("--template", default="", choices=("", *templates.TEMPLATES), metavar="ID")
    parser.add_argument("--task", default="", help="o pedido, se não usar um modelo pronto")
    parser.add_argument("--every", type=int, default=0, metavar="MIN", help="intervalo em minutos")
    parser.add_argument("--at", default="", metavar="HH:MM", help="todo dia neste horário")
    parser.add_argument("--event", default="", choices=("", *agents.EVENTS), metavar="GATILHO",
                        help=f"quando algo acontecer: {', '.join(agents.EVENTS)}")  # fmt: skip
    parser.add_argument("--source", action="append", default=[], metavar="FONTE",
                        help="o que ele lê antes: aparelho, memoria, pagina:URL, arquivo:NOME, "
                        "registro:SERVIÇO ou agente:NOME (pode repetir)")  # fmt: skip
    parser.add_argument("--daily", type=int, default=0, help="teto de rodadas por dia")
    parser.add_argument("--measures", action="store_true", help="o mesmo que --source aparelho")
    parser.add_argument("--save", choices=YES_NO, help="guarda cada resposta num arquivo por dia")
    parser.add_argument("--telegram", choices=YES_NO, help="manda no seu Telegram")
    parser.add_argument(
        "--allow",
        choices=YES_NO,
        default="nao",
        help="libera sair do aparelho, ou rodar modelo aqui",
    )
    add_apply_flags(parser)


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("agents", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="os seus agentes e quando cada um roda")
    actions.add_parser("tools", help="programas de IA instalados e como instalar os outros")
    actions.add_parser("templates", help="os modelos prontos e o que cada um precisa")
    create = actions.add_parser("create", help="cria um agente")
    create.add_argument("name")
    _shape(create, needed=True)
    _shape(actions.add_parser("try", help="roda uma vez sem criar, para ver a resposta"), True)
    edit = actions.add_parser("edit", help="muda um agente e guarda as respostas dele")
    edit.add_argument("name")
    _shape(edit, needed=False)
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
    """Junta IA, fontes e Telegram num `run_one` pronto para usar."""
    from ryx.ai import bot, dialogue
    from ryx.ai.telegram import Telegram
    from ryx.dashboard.service import Service
    from ryx.work.facts import active_events

    service = Service(ctx)

    def answer(agent: dict[str, Any], text: str) -> tuple[str, str]:
        fresh, flags = service.settings()  # config relida: teto e módulo valem na hora
        if not flags.get("ai", False):
            raise UserError("módulo ai desligado em modules.toml")
        history = [{"role": "user", "content": text}]
        names = [name for name in (agent["brain"], agent["reserve"]) if name]
        found, by = dialogue.first_answer(
            fresh, names, history, os.environ, agent["share"], agent["heavy"], duty.SYSTEM
        )
        return found.text.strip(), by

    def deliver(agent: dict[str, Any], text: str) -> None:
        saved = bot.load(ctx.paths)
        if saved is None:
            raise UserError("Telegram não configurado")
        Telegram(saved["token"]).send(saved["owner"], f"{agent['name']}\n\n{text}")

    def log(name: str) -> str:
        return "\n".join(service.service_log(name)["lines"][-LOG_LINES:])

    readers = {
        "aparelho": lambda _value: duty.measures_text(service.snapshot()),
        "pagina": web.fetch,
        "arquivo": lambda name: duty.read_file(ctx.paths, name),
        "registro": log,
        "agente": lambda name: agents.last_answer(ctx.paths, name),
    }

    def events() -> set[str]:
        found = service.snapshot()
        node, unit = found["node"], found["server"]
        items = unit.get("services") or [] if unit["status"] == "ok" else []
        failing = any(item["state"] == services.FAILING for item in items)
        facts = scheduler.read_facts(node if node["status"] == "ok" else {})
        return active_events(facts, failing)

    def work(name: str, active: Collection[str] = (), forced: bool = False) -> Any:
        return duty.run_one(ctx.paths, name, answer, readers, deliver, ctx.logger, forced, active)

    return Runner(work, answer, readers, events)


@dataclass(frozen=True)
class Runner:
    work: Callable[..., tuple[bool, str] | None]
    answer: duty.Answer
    readers: dict[str, Callable[[str], str]]
    events: Callable[[], set[str]]


def _when(item: dict[str, Any]) -> str:
    if item["at"]:
        return f"todo dia às {item['at']}"
    if item["event"]:
        return f"quando {agents.EVENTS[item['event']]}, no máximo a cada {item['every']} min"
    return f"a cada {item['every']} min"


def _list(ctx: Context) -> int:
    found = agents.overview(ctx.paths)
    if not found:
        ctx.out("nenhum agente; veja os modelos prontos em: ryx agents templates")
    for item in found:
        state = "pausado" if not item["enabled"] else f"próxima {item['next_run'] or 'no gatilho'}"
        reserve = f" (reserva: {brains.label(item['reserve'])})" if item["reserve"] else ""
        ctx.out(
            f"{item['name']}: {brains.label(item['brain'])}{reserve}, {_when(item)}, {state}, "
            f"{item['today']} de {item['daily']} hoje"
        )
    return 0


def _templates(ctx: Context) -> int:
    for key, item in templates.TEMPLATES.items():
        needs = f" Precisa de --source {item.needs}:..." if item.needs else ""
        ctx.out(f"{key}: {item.name}. {item.about}{needs}")
    ctx.out(f"arquivos que os agentes podem ler ficam em {agent_files(ctx.paths)}")
    return 0


def _tools(ctx: Context) -> int:
    for item in templates.tools(shutil.which):
        state = "instalado" if item["found"] else f"instalar: {item['install']}"
        ctx.out(f"{item['name']} ({item['command']}): {state}")
    return 0


def _build(ctx: Context, name: str, args: argparse.Namespace) -> dict[str, Any]:
    from ryx.ai import bot

    allow = args.allow == "sim"
    agent = agents.make(
        name,
        args.brain,
        args.every,
        template=args.template,
        task=args.task,
        share=allow,
        heavy=allow,
        telegram=args.telegram == "sim",
        measures=True if args.measures else None,
        daily=args.daily,
        reserve=args.reserve or "",
        at=args.at,
        event=args.event,
        sources=args.source,
        save=args.save == "sim",
        here=lambda brain: brains.stays(ctx.paths, brain),
    )
    used = [who for who in (agent["brain"], agent["reserve"]) if who]
    # A marca guardada é só a que faz falta: liberar a nuvem não libera modelo pesado, nem o oposto.
    agent["share"] = any(not brains.stays(ctx.paths, who) for who in used)
    agent["heavy"] = any(brains.stays(ctx.paths, who) for who in used)
    for who in used:
        if who.startswith(accounts.PREFIX):
            accounts.get(ctx.paths, who)  # conta que não existe é dita agora, não às 3 da manhã
    if agent["telegram"] and bot.load(ctx.paths) is None:
        raise UserError("para mandar no Telegram, ligue antes o seu bot: ryx bot setup")
    return agent


def _describe(ctx: Context, agent: dict[str, Any]) -> None:
    ctx.out(f"  quem responde: {brains.label(agent['brain'])}")
    if agent["reserve"]:
        ctx.out(f"  se falhar: {brains.label(agent['reserve'])}")
    ctx.out(f"  roda {_when(agent)}, até {agent['daily']} por dia")
    ctx.out(f"  pedido: {printable(agent['task'], 400)}")
    words = {
        "aparelho": "bateria, memória, disco e os nomes dos serviços",
        "memoria": "as próprias 3 últimas respostas",
    }
    for source in agent["sources"]:
        ctx.out(f"  lê antes: {words.get(source, source)}")
    if agent["share"]:
        ctx.out("  tudo isso sai do aparelho a cada rodada, e pode custar na sua conta")
    if agent["heavy"]:
        ctx.out("  o modelo roda aqui: esquenta e gasta bateria")
    if agent["save"]:
        ctx.out(f"  guarda as respostas em {agents.answers_folder(ctx.paths, agent['name'])}")
    ctx.out("  a resposta é só texto: o agente não executa nada")


def _create(ctx: Context, args: argparse.Namespace) -> int:
    agent = _build(ctx, args.name, args)
    agents.refuse_new(ctx.paths, args.name)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] criar o agente {args.name} ({decision.reason}):")
        _describe(ctx, agent)
        return 0
    agents.add(ctx.paths, agent)
    ctx.logger.info("agente %s criado", args.name)
    ctx.out(f"{args.name}: criado")
    ctx.out("os agentes só rodam com o serviço no ar: ryx agents serve --apply --yes")
    return 0


def _try(ctx: Context, args: argparse.Namespace) -> int:
    agent = _build(ctx, "teste", args)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] rodar uma vez, sem criar nada ({decision.reason}):")
        _describe(ctx, agent)
        return 0
    runner = _runner(ctx)
    readers = {**runner.readers, "memoria": lambda _value: duty.past_answers(agent)}
    text, by = runner.answer(agent, agent["task"] + duty.gather(agent, readers))
    for line in _lines(text):
        ctx.out(line)
    ctx.out(f"[quem respondeu: {brains.label(by)}; nada foi guardado]")
    return 0


def _change(ctx: Context, args: argparse.Namespace) -> int:
    """Junta o que veio com o que o agente já tinha e confere tudo de novo."""
    old = agents.get(ctx.paths, args.name)
    if args.template:
        raise UserError("para trocar de modelo pronto, crie outro agente")
    fresh_time = args.at or args.event or args.every
    merged = argparse.Namespace(
        brain=args.brain or old["brain"],
        reserve=old["reserve"] if args.reserve is None else args.reserve,
        template="",
        task=args.task or old["task"],
        every=args.every or (0 if fresh_time else old["every"]),
        at=args.at or ("" if fresh_time else old["at"]),
        event=args.event or ("" if fresh_time else old["event"]),
        source=args.source or old["sources"],
        daily=args.daily or (0 if fresh_time else old["daily"]),
        measures=args.measures,
        save=args.save or ("sim" if old["save"] else "nao"),
        telegram=args.telegram or ("sim" if old["telegram"] else "nao"),
        allow=args.allow,
    )
    if merged.brain == old["brain"] and merged.reserve == old["reserve"]:
        merged.allow = "sim"  # a mesma IA já liberada; IA nova pede a marca de novo
    agent = {**_build(ctx, args.name, merged), "template": old.get("template", "")}
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] mudar o agente {args.name} ({decision.reason}). Ele fica assim:")
        _describe(ctx, agent)
        return 0
    agents.change(ctx.paths, agent)
    ctx.out(f"{args.name}: mudado; as respostas antigas continuam")
    return 0


def _show(ctx: Context, name: str) -> int:
    agent = agents.get(ctx.paths, name)
    ctx.out(f"{name}: {brains.label(agent['brain'])}, {_when(agent)}")
    ctx.out(f"pedido: {printable(agent['task'], agents.MAX_TASK_CHARS)}")
    if not agent["history"]:
        ctx.out("ainda não rodou")
    for item in agent["history"]:
        ctx.out("")
        by = f" ({brains.label(str(item['by']))})" if item.get("by") else ""
        ctx.out(f"{item.get('at')} {'respondeu' if item.get('ok') else 'falhou'}{by}")
        for line in _lines(str(item.get("text"))):
            ctx.out(f"  {line}")
    return 0


def _once(ctx: Context, args: argparse.Namespace) -> int:
    agent = agents.get(ctx.paths, args.name)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        where = "sai do aparelho" if agent["share"] else "fica no aparelho"
        ctx.out(f"[simulação] rodar {args.name} agora com {brains.label(agent['brain'])}: "
                f"o pedido {where}")  # fmt: skip
        ctx.out(f"  conta no teto do dia, que é {agent['daily']} ({decision.reason})")
        return 0
    found = _runner(ctx).work(args.name, forced=True)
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
            runner = _runner(ctx)
            duty.loop(ctx.paths, runner.work, ctx.logger, events=runner.events)
    except LockBusy:
        raise UserError("os agentes já estão rodando neste aparelho") from None
    return 0


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action == "serve":
        notes = ["roda só os agentes que você criou, um por vez, e não executa nada"]
        command = hosting.own_command("agents", "run")
        home = ctx.paths.home
        hosting.host(ctx, agents.SERVICE, command, home, args.apply, args.yes, notes)
        return 0
    if args.action in ("pause", "resume", "remove"):
        return _edit(ctx, args)
    if args.action == "show":
        return _show(ctx, args.name)
    simple = {"list": _list, "tools": _tools, "run": _run, "templates": _templates}
    if args.action in simple:
        return simple[args.action](ctx)
    written = {"create": _create, "try": _try, "edit": _change, "once": _once}
    return written[args.action](ctx, args)
