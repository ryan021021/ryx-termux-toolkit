"""IA pela CLI: ferramentas instaladas, adaptadores (ADR-0009), pergunta e proposta de tarefa.

Nunca imprime o valor de chave nenhuma, e nunca executa o que um modelo escreveu.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
from collections.abc import Callable, Mapping

from ryx import facts, providers, scheduler
from ryx.config import AI_ADAPTERS
from ryx.modules import OK, WARN, Check, UserError, render_checks
from ryx.permissions import inside
from ryx.platform import run_text
from ryx.providers import Provider, ProviderError
from ryx.registry import Context, ModuleSpec
from ryx.text import printable

SPEC = ModuleSpec("ai", "IA opcional: detecta ferramentas, pergunta e propõe tarefas")
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
KEY_VARS = {
    "claude": ("ANTHROPIC_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "codex": ("OPENAI_API_KEY",),
}
VERSION_MAX = 80


def check_provider(
    name: str,
    env: Mapping[str, str],
    which: Callable[[str], str | None] = shutil.which,
    runner: Callable[[list[str]], str | None] = run_text,
) -> Check:
    if not NAME_RE.match(name):
        raise UserError(f"nome de provider inválido: {name!r}")
    path = which(name)
    if path is None:
        return Check(
            name, WARN, "não instalado", "instale o CLI do provider (veja docs/MODULES.md)"
        )
    first = (runner([path, "--version"]) or "versão desconhecida").splitlines()[0]
    version = printable(first, VERSION_MAX)
    names = KEY_VARS.get(name, ())
    has_key = any(env.get(var) for var in names)
    key_note = (
        "chave no ambiente: sim"
        if has_key
        else "chave no ambiente: não"
        if names
        else "sem chave conhecida"
    )
    return Check(name, OK, f"{version}; {key_note}")


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("ai", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("check", help="CLIs de IA instaladas e se há chave no ambiente")
    actions.add_parser("status", help="estado de cada adaptador, medido agora")
    ask = actions.add_parser("ask", help="pergunta ao modelo e mostra a resposta")
    propose = actions.add_parser("propose", help="sugere uma tarefa; não executa nada")
    for sub in (ask, propose):
        sub.add_argument("text", help="o pedido")
        sub.add_argument("--adapter", choices=AI_ADAPTERS, help="padrão: ai.adapter da config")
        sub.add_argument(
            "--yes", action="store_true", help="aceita rodar modelo em celular de perfil pessoal"
        )
        sub.add_argument(
            "--share", action="store_true", help="deixa o pedido sair do aparelho (claude)"
        )
    ask.add_argument("--max-tokens", type=int, help="teto da resposta no llama (padrão: 256)")


_SETTINGS = ("llama_url", "timeout_seconds", "claude_max_usd")


def _build(ctx: Context, name: str, env: Mapping[str, str]) -> Provider:
    settings = {key: ctx.config.get("ai", key) for key in _SETTINGS}
    return providers.build(name, settings, env)


def _check_device(ctx: Context, provider: Provider, yes: bool) -> None:
    """Modelo local esquenta e gasta bateria: confere o aparelho antes, com os limites do perfil."""
    if provider.name == "rules":
        return
    profile = ctx.config.get("worker", "profile")
    found = facts.measure_facts(ctx.platform.is_termux, profile, ctx.paths.state_dir, 0)
    verdict = scheduler.judge(scheduler.Requirements(scheduler.LIGHT), found, {})
    if not verdict.ok:
        why = "; ".join(reason.detail for reason in verdict.refusals)
        raise UserError(f"este aparelho não aguenta agora: {why}")
    if provider.external:
        return  # o modelo roda fora; aqui só valem os limites acima
    limits = scheduler.limits(found)
    if found.mobile is not False and not (limits and limits.heavy) and not yes:
        raise UserError(
            "rodar modelo é tarefa pesada, e este aparelho é de perfil pessoal ou de pouca memória "
            "(ou não deu para saber se é móvel); se quiser mesmo assim, acrescente --yes"
        )


def _check_share(provider: Provider, share: bool) -> None:
    if provider.external and not share:
        raise UserError(
            f"{provider.name} manda o pedido para fora do aparelho e gasta a sua conta; "
            "se quiser, acrescente --share"
        )


def _cost(reply: providers.Reply) -> str:
    return "" if reply.cost_usd is None else f"; custo estimado US$ {reply.cost_usd:.4f}"


def _status(_args: argparse.Namespace, ctx: Context, env: Mapping[str, str]) -> int:
    for name in AI_ADAPTERS:
        provider = _build(ctx, name, env)
        status = provider.probe()
        ctx.out(f"{name}: {status.state} ({status.detail})")
        ctx.out(f"  faz: {', '.join(sorted(provider.supports))}; não faz: streaming, ferramentas")
        if status.model:
            context = status.context_tokens or "não informado"
            ctx.out(f"  modelo: {status.model}; contexto: {context}")
    return 0


def _ask(args: argparse.Namespace, ctx: Context, env: Mapping[str, str]) -> int:
    provider = _build(ctx, args.adapter or ctx.config.get("ai", "adapter"), env)
    if providers.GENERATE not in provider.supports:
        raise UserError(f"o adaptador {provider.name} não gera texto; use --adapter llama")
    if provider.external and args.max_tokens is not None:
        raise UserError(f"--max-tokens não vale para {provider.name}; use ai.claude_max_usd")
    max_tokens = 256 if args.max_tokens is None else args.max_tokens
    providers.check_prompt(args.text, max_tokens)
    _check_share(provider, args.share)
    _check_device(ctx, provider, args.yes)
    reply = provider.generate(args.text, max_tokens)
    ctx.out(reply.text)
    note = {"limit": "; cortada no teto de tokens", "unknown": "; fim não informado"}
    used = "?" if reply.prompt_tokens is None else reply.prompt_tokens
    made = "?" if reply.output_tokens is None else reply.output_tokens
    end = note.get(reply.stop, "") + _cost(reply)
    ctx.out(f"[{provider.name}: {used} tokens lidos, {made} gerados{end}]")
    return 0


def _propose(args: argparse.Namespace, ctx: Context, env: Mapping[str, str]) -> int:
    provider = _build(ctx, args.adapter or ctx.config.get("ai", "adapter"), env)
    providers.check_prompt(args.text)
    _check_share(provider, args.share)
    _check_device(ctx, provider, args.yes)
    reply = provider.propose(args.text)
    action = providers.parse_action(reply.text)
    target = ctx.paths.config_dir / action.path
    if not inside(ctx.paths.config_dir, target) or not target.is_file():
        raise UserError(
            f"{provider.name} sugeriu {action.kind} de um arquivo que não existe na pasta de "
            f"config: {shlex.quote(action.path)}"
        )
    ctx.out(f"proposta de {provider.name}: {action.kind} em {action.path}{_cost(reply)}")
    ctx.out("nada foi executado; confira e, se quiser, rode:")
    ctx.out(f"  ryx tasks submit {action.kind} {shlex.quote(action.path)} --apply")
    return 0


def _check(ctx: Context, env: Mapping[str, str]) -> int:
    checks = [check_provider(name, env) for name in ctx.config.get("ai", "providers")]
    for line in render_checks(checks):
        ctx.out(line)
    return 0


_HANDLERS = {"status": _status, "ask": _ask, "propose": _propose}


def run(args: argparse.Namespace, ctx: Context, env: Mapping[str, str] | None = None) -> int:
    environment = os.environ if env is None else env
    if args.action == "check":
        return _check(ctx, environment)
    try:
        return _HANDLERS[args.action](args, ctx, environment)
    except ProviderError as exc:
        hint = "; tente de novo daqui a pouco" if exc.retry else ""
        raise UserError(f"{exc}{hint}") from exc
