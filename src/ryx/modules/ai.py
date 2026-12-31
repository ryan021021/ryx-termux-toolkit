"""IA pela CLI: ferramentas instaladas, adaptadores (ADR-0009), pergunta e proposta de tarefa.

Nunca imprime o valor de chave nenhuma, e nunca executa o que um modelo escreveu.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import shlex
import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from ryx.ai import accounts, brains, colab, grok, logins, providers
from ryx.ai.providers import Provider, ProviderError
from ryx.core.config import AI_ADAPTERS
from ryx.core.outcome import OK, WARN, Check, UserError, add_apply_flags, render_checks
from ryx.core.permissions import Risk, decide, inside
from ryx.core.platform import run_text
from ryx.core.registry import Context, ModuleSpec
from ryx.core.text import printable
from ryx.network import mesh_help
from ryx.work import facts, scheduler

SPEC = ModuleSpec("ai", "IA opcional: detecta ferramentas, pergunta e propõe tarefas")
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
KEY_VARS = {
    "claude": ("ANTHROPIC_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "codex": ("OPENAI_API_KEY",),
}
VERSION_MAX = 80
ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
MAX_CHAT_BYTES = 64 * 1024
CHAT_HELP = "/clear limpa a conversa, /think mostra ou esconde o raciocínio, /exit sai"


def check_provider(
    name: str,
    env: Mapping[str, str],
    which: Callable[[str], str | None] = shutil.which,
    runner: Callable[[list[str]], str | None] = run_text,
) -> Check:
    if not NAME_RE.fullmatch(name):
        raise UserError(f"nome de provider inválido: {name!r}")
    path = which(name)
    if path is None:
        return Check(
            name,
            WARN,
            "não instalado",
            "instale o CLI do provider (veja docs/architecture/MODULES.md)",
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


def _adapter(text: str) -> str:
    return text if text == "rules" else brains.argument(text)


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("ai", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("check", help="CLIs de IA instaladas e se há chave no ambiente")
    actions.add_parser("status", help="estado de cada adaptador, medido agora")
    ask = actions.add_parser("ask", help="pergunta ao modelo e mostra a resposta")
    chat = actions.add_parser("chat", help="conversa com histórico: Colab, Grok, mesh ou conta")
    propose = actions.add_parser("propose", help="sugere uma tarefa; não executa nada")
    for sub in (ask, propose):
        sub.add_argument("text", help="o pedido")
    for sub in (ask, chat, propose):
        sub.add_argument(
            "--adapter",
            type=_adapter,
            metavar="QUEM",
            help=f"{', '.join(AI_ADAPTERS)}, mesh ou conta:NOME (padrão: ai.adapter da config)",
        )
        sub.add_argument(
            "--yes", action="store_true", help="aceita rodar modelo em celular de perfil pessoal"
        )
        sub.add_argument(
            "--share",
            action="store_true",
            help="deixa o pedido sair do aparelho (claude, colab, grok, mesh, contas de fora)",
        )
    for sub in (ask, chat):
        sub.add_argument(
            "--max-tokens",
            type=int,
            help="teto da resposta (padrão: 256; no colab, o do colab-set)",
        )
        sub.add_argument("--show-think", action="store_true", help="mostra o raciocínio do modelo")
    setup = actions.add_parser(
        "colab-set",
        help="guarda endereço, token e modelo do Colab",
        allow_abbrev=False,  # senão `--token SEGREDO` valeria como --token-env
    )
    setup.add_argument("--url", required=True, help="endereço do túnel: https://NOME")
    setup.add_argument("--token-env", metavar="VAR", help="variável com o token (padrão: pergunta)")
    setup.add_argument("--model", help="padrão: o que o servidor disser")
    setup.add_argument("--context", type=int, default=colab.DEFAULT_CONTEXT)
    setup.add_argument("--max-tokens", type=int, default=colab.DEFAULT_REPLY_TOKENS)
    setup.add_argument("--no-opencode", action="store_true", help="não atualiza o OpenCode")
    add_apply_flags(setup)
    add_apply_flags(actions.add_parser("colab-remove", help="apaga endereço e token do Colab"))
    account = actions.add_parser(
        "grok-set",
        help="guarda a chave da xAI e os limites do Grok",
        allow_abbrev=False,
    )
    account.add_argument("--key-env", metavar="VAR", help="variável com a chave (padrão: pergunta)")
    account.add_argument("--model", default=grok.DEFAULT_MODEL, help="padrão: %(default)s")
    account.add_argument("--max-tokens", type=int, default=grok.DEFAULT_REPLY_TOKENS)
    account.add_argument(
        "--daily", type=int, default=grok.DEFAULT_DAILY, help="teto de perguntas por dia"
    )
    add_apply_flags(account)
    add_apply_flags(actions.add_parser("grok-remove", help="apaga a chave da xAI deste aparelho"))
    sync = actions.add_parser("opencode-sync", help="aponta o OpenCode para o modelo do Colab")
    add_apply_flags(sync)


def build(ctx: Context, name: str, env: Mapping[str, str]) -> Provider:
    timeout = ctx.config.get("ai", "timeout_seconds")
    if name == brains.MESH:
        return mesh_help.MeshBrain(ctx.paths, timeout)
    if name.startswith(accounts.PREFIX):
        mine = accounts.get(ctx.paths, name)
        fresh = (lambda: logins.current_key(ctx.paths, mine.name)) if mine.until else None
        return providers.Compat(mine, timeout, lambda: accounts.spend(ctx.paths, mine), fresh)
    saved = colab.load(ctx.paths) if name == "colab" else None
    account = grok.load(ctx.paths) if name == "grok" else None

    def spend() -> None:
        if account is not None:
            grok.spend(ctx.paths, account.daily)

    return providers.build(name, ctx.config.values["ai"], env, saved, account, spend)


def check_device(
    ctx: Context, provider: Provider, yes: bool, how: str = "acrescente --yes"
) -> None:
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
            f"(ou não deu para saber se é móvel); se quiser mesmo assim, {how}"
        )


def _check_share(provider: Provider, share: bool, how: str = "acrescente --share") -> None:
    if provider.external and not share:
        paid = provider.name in ("claude", "grok") or provider.name.startswith(accounts.PREFIX)
        cost = " e pode gastar a sua conta" if paid else ""
        raise UserError(
            f"{provider.name} manda o pedido para fora do aparelho{cost}; se quiser, {how}"
        )


def _cost(reply: providers.Reply) -> str:
    return "" if reply.cost_usd is None else f"; custo estimado US$ {reply.cost_usd:.4f}"


def _status(_args: argparse.Namespace, ctx: Context, env: Mapping[str, str]) -> int:
    try:
        mine = [account.brain for account in accounts.load(ctx.paths).values()]
    except UserError as exc:
        ctx.out(f"contas: {providers.CONFIGURATION_REQUIRED} ({exc})")
        mine = []
    for name in (*AI_ADAPTERS, brains.MESH, *mine):
        try:
            provider = build(ctx, name, env)
        except UserError as exc:  # arquivo do Colab estragado não esconde os outros
            ctx.out(f"{name}: {providers.CONFIGURATION_REQUIRED} ({exc})")
            continue
        status = provider.probe()
        ctx.out(f"{name}: {status.state} ({status.detail})")
        ctx.out(f"  faz: {', '.join(sorted(provider.supports))}; não faz: streaming, ferramentas")
        if status.model:
            context = status.context_tokens or "não informado"
            ctx.out(f"  modelo: {status.model}; contexto: {context}")
    if colab.legacy_path(ctx.paths).exists():
        ctx.out(
            f"aviso: {colab.legacy_path(ctx.paths)} tem o token numa pasta que entra no backup; "
            "ryx ai colab-set guarda em outro lugar e apaga esse arquivo"
        )
    return 0


def _show(ctx: Context, reply: providers.Reply, think: bool) -> None:
    if think and reply.thinking:
        ctx.out(f"<think>\n{reply.thinking}\n</think>")
    ctx.out(reply.text)


def _ask(args: argparse.Namespace, ctx: Context, env: Mapping[str, str]) -> int:
    provider = build(ctx, args.adapter or ctx.config.get("ai", "adapter"), env)
    if providers.GENERATE not in provider.supports:
        raise UserError(f"o adaptador {provider.name} não gera texto; use --adapter llama")
    if provider.name == "claude" and args.max_tokens is not None:
        raise UserError(f"--max-tokens não vale para {provider.name}; use ai.claude_max_usd")
    max_tokens = provider.default_tokens if args.max_tokens is None else args.max_tokens
    providers.check_prompt(args.text, max_tokens, provider.top_tokens)
    _check_share(provider, args.share)
    check_device(ctx, provider, args.yes)
    reply = provider.generate(args.text, max_tokens)
    _show(ctx, reply, getattr(args, "show_think", False))
    note = {"limit": "; cortada no teto de tokens", "unknown": "; fim não informado"}
    used = "?" if reply.prompt_tokens is None else reply.prompt_tokens
    made = "?" if reply.output_tokens is None else reply.output_tokens
    end = note.get(reply.stop, "") + _cost(reply)
    ctx.out(f"[{provider.name}: {used} tokens lidos, {made} gerados{end}]")
    return 0


def _trim(history: list[dict[str, str]]) -> bool:
    """Tira as trocas mais antigas até caber; a pergunta atual, a última, sempre fica."""
    cut = False
    while len(history) > 1 and sum(len(m["content"].encode()) for m in history) > MAX_CHAT_BYTES:
        del history[:2]
        cut = True
    return cut


def _chat(args: argparse.Namespace, ctx: Context, env: Mapping[str, str]) -> int:
    provider = build(ctx, args.adapter or ctx.config.get("ai", "adapter"), env)
    if providers.CHAT not in provider.supports:
        raise UserError(f"{provider.name} não tem conversa; use colab, grok, mesh ou uma conta")
    max_tokens = provider.default_tokens if args.max_tokens is None else args.max_tokens
    providers.check_prompt("oi", max_tokens, provider.top_tokens)
    _check_share(provider, args.share)
    check_device(ctx, provider, args.yes)
    think, history = args.show_think, []
    ctx.out(f"conversa com {brains.label(provider.name)}; {CHAT_HELP}")
    for line in iter(sys.stdin.readline, ""):
        text = line.strip()
        if text in ("/exit", "/quit", "sair"):
            break
        if text == "/clear":
            history = []
            ctx.out("conversa limpa")
        elif text == "/think":
            think = not think
            ctx.out(f"raciocínio: {'mostrar' if think else 'esconder'}")
        elif text:
            history.append({"role": "user", "content": text})
            try:
                providers.check_prompt(text)
                if _trim(history):
                    ctx.out("[a conversa ficou longa: o começo saiu]")
                reply = provider.chat(history, max_tokens)
            except ProviderError as exc:
                history.pop()  # a pergunta sem resposta não entra na próxima
                ctx.out(f"erro: {exc}")
                continue
            history.append({"role": "assistant", "content": reply.text})
            _show(ctx, reply, think)
            if reply.stop == "limit":
                ctx.out("[cortada no teto de tokens]")
    return 0


def converse(
    ctx: Context,
    name: str,
    history: list[dict[str, str]],
    env: Mapping[str, str],
    share: bool,
    heavy: bool,
    system: str = "",
) -> providers.Reply:
    """Uma resposta para painel, agente e bot, com as travas de `ask` e `chat`.

    Só quem sabe conversar tem memória; `system` diz ao modelo como responder.
    """
    provider = build(ctx, name, env)
    text = history[-1]["content"]
    providers.check_prompt(text)
    _check_share(provider, share, "marque que o pedido pode sair do aparelho")
    check_device(ctx, provider, heavy, "marque que pode rodar modelo aqui")
    if providers.GENERATE not in provider.supports:
        return provider.propose(text)
    if providers.CHAT in provider.supports:
        sent = [dict(message) for message in history]
        _trim(sent)
        return provider.chat(sent, provider.default_tokens, system or providers.SYSTEM)
    if isinstance(provider, providers.ClaudeCode):
        return provider.generate(text, provider.default_tokens, system)
    return provider.generate(f"{system}\n\n{text}" if system else text, provider.default_tokens)


def first_answer(
    ctx: Context,
    names: Sequence[str],
    history: list[dict[str, str]],
    env: Mapping[str, str],
    share: bool,
    heavy: bool,
    system: str = "",
) -> tuple[providers.Reply, str]:
    """Tenta cada IA na ordem que a pessoa escolheu. Devolve a resposta e quem respondeu.

    A reserva só entra se estiver em `names`: nada aqui troca de provedor por conta própria.
    """
    problems = []
    for name in names:
        try:
            return converse(ctx, name, history, env, share, heavy, system), name
        except (UserError, providers.ProviderError, OSError) as exc:
            problems.append(f"{brains.label(name)}: {exc}")
    raise UserError("; ".join(problems) or "ninguém escolhido para responder")


def _read_token(args: argparse.Namespace, env: Mapping[str, str]) -> str:
    if args.token_env:
        if not ENV_NAME_RE.fullmatch(args.token_env):  # sem citar: pode ser o próprio token
            raise UserError("--token-env recebe o NOME de uma variável, não o token")
        token = env.get(args.token_env, "").strip()
        if not token:
            raise UserError(f"a variável {args.token_env} está vazia")
        return token
    if not sys.stdin.isatty():
        raise UserError("rode num terminal, para digitar o token, ou use --token-env VAR")
    return getpass.getpass("token do servidor do Colab (não aparece; vazio se não tiver): ").strip()


def _sync_opencode(ctx: Context, saved: colab.Settings, current: Mapping[str, object]) -> None:
    merged = colab.merge_opencode(current, saved, colab.instructions_path(ctx.paths))
    original = colab.write_opencode(ctx.paths, merged)
    ctx.out(f"OpenCode aponta para colab/{saved.model}: {colab.opencode_path(ctx.paths)}")
    if original is not None:
        ctx.out(f"a config de antes do ryx está em {original}")


def _colab_set(args: argparse.Namespace, ctx: Context, env: Mapping[str, str]) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    url = colab.normalize_url(args.url)
    colab.check(colab.Settings(url, "", args.model or "auto", args.context, args.max_tokens))
    current = {} if args.no_opencode else colab.read_opencode(ctx.paths)
    follow = colab.uses_colab(current)
    if not decision.execute:
        ctx.out(f"[simulação] guardar {url} e o token em {colab.secret_path(ctx.paths)}")
        if args.model is None:
            ctx.out("[simulação] perguntar ao servidor qual é o modelo, mandando o token a ele")
        if follow:
            ctx.out(f"[simulação] atualizar {colab.opencode_path(ctx.paths)}")
        ctx.out(f"[simulação] nada gravado ({decision.reason})")
        return 0
    token = _read_token(args, env)
    saved = colab.check(
        colab.Settings(url, token, args.model or "auto", args.context, args.max_tokens)
    )
    if args.model is None:
        name = providers.Colab(saved, providers.PROBE_TIMEOUT_S).model()
        if name is None:
            raise UserError("o servidor não disse qual é o modelo: informe com --model")
        saved = colab.check(replace(saved, model=name))
    colab.save(ctx.paths, saved)
    kept = "guardado, sem mostrar" if token else "nenhum"
    ctx.out(f"Colab: {url}, modelo {saved.model}, token {kept}")
    if follow:
        _sync_opencode(ctx, saved, current)
    ctx.out('experimente: ryx ai ask "oi" --adapter colab --share')
    return 0


def _colab_remove(args: argparse.Namespace, ctx: Context, _env: Mapping[str, str]) -> int:
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] apagar endereço e token do Colab ({decision.reason})")
        return 0
    ctx.out("Colab: apagado deste aparelho" if colab.remove(ctx.paths) else "nada guardado")
    if colab.uses_colab(colab.read_opencode(ctx.paths)):
        ctx.out(f"o token continua em {colab.opencode_path(ctx.paths)}: tire 'colab' de lá à mão")
    return 0


def _opencode_sync(args: argparse.Namespace, ctx: Context, _env: Mapping[str, str]) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    saved = colab.load(ctx.paths)
    if saved is None:
        raise UserError("Colab não configurado: rode ryx ai colab-set --url ENDEREÇO --apply --yes")
    current = colab.read_opencode(ctx.paths)
    if not decision.execute:
        where = colab.opencode_path(ctx.paths)
        ctx.out(f"[simulação] apontar {where} para colab/{saved.model}, com o token dentro")
        ctx.out(f"[simulação] nada gravado ({decision.reason})")
        return 0
    _sync_opencode(ctx, saved, current)
    return 0


def _read_key(args: argparse.Namespace, env: Mapping[str, str]) -> str:
    if args.key_env:
        if not ENV_NAME_RE.fullmatch(args.key_env):  # sem citar: pode ser a própria chave
            raise UserError("--key-env recebe o NOME de uma variável, não a chave")
        return env.get(args.key_env, "").strip()
    if not sys.stdin.isatty():
        raise UserError("rode num terminal, para digitar a chave, ou use --key-env VAR")
    return getpass.getpass("chave da xAI, de console.x.ai (não aparece): ").strip()


def _grok_set(args: argparse.Namespace, ctx: Context, env: Mapping[str, str]) -> int:
    grok.check(grok.Settings("x" * 20, args.model, args.max_tokens, args.daily))
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] guardar a chave da xAI ({decision.reason}):")
        ctx.out(f"  em {grok.secret_path(ctx.paths)}, só para o seu usuário e fora do backup")
        ctx.out(f"  modelo {args.model}, até {args.max_tokens} tokens por resposta")
        ctx.out(f"  no máximo {args.daily} perguntas por dia; a xAI cobra por uso na sua conta")
        return 0
    saved = grok.check(grok.Settings(_read_key(args, env), args.model, args.max_tokens, args.daily))
    status = providers.Grok(saved, providers.PROBE_TIMEOUT_S).probe()
    if status.state != providers.HEALTHY:
        raise UserError(f"nada foi guardado: {status.detail}")
    grok.save(ctx.paths, saved)
    ctx.out(f"Grok: chave conferida e guardada, sem mostrar; modelo {saved.model}")
    ctx.out('experimente: ryx ai ask "oi" --adapter grok --share')
    return 0


def _grok_remove(args: argparse.Namespace, ctx: Context, _env: Mapping[str, str]) -> int:
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] apagar a chave da xAI deste aparelho ({decision.reason})")
        return 0
    ctx.out("Grok: apagado deste aparelho" if grok.remove(ctx.paths) else "nada guardado")
    ctx.out("para a chave deixar de valer em qualquer lugar, revogue em console.x.ai")
    return 0


def _propose(args: argparse.Namespace, ctx: Context, env: Mapping[str, str]) -> int:
    provider = build(ctx, args.adapter or ctx.config.get("ai", "adapter"), env)
    providers.check_prompt(args.text)
    _check_share(provider, args.share)
    check_device(ctx, provider, args.yes)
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


_HANDLERS = {
    "status": _status,
    "ask": _ask,
    "chat": _chat,
    "propose": _propose,
    "colab-set": _colab_set,
    "colab-remove": _colab_remove,
    "opencode-sync": _opencode_sync,
    "grok-set": _grok_set,
    "grok-remove": _grok_remove,
}


def run(args: argparse.Namespace, ctx: Context, env: Mapping[str, str] | None = None) -> int:
    environment = os.environ if env is None else env
    if args.action == "check":
        return _check(ctx, environment)
    try:
        return _HANDLERS[args.action](args, ctx, environment)
    except ProviderError as exc:
        hint = "; tente de novo daqui a pouco" if exc.retry else ""
        raise UserError(f"{exc}{hint}") from exc
