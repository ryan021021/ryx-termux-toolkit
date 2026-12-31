"""Perguntar e conversar com a IA escolhida, com os limites do aparelho e do custo."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ryx.ai import accounts, adapters, brains, colab, grok, logins, mesh_help, providers
from ryx.ai.adapters.claude import ClaudeCode
from ryx.ai.adapters.colab import SYSTEM
from ryx.ai.adapters.compat import Compat
from ryx.ai.providers import Provider
from ryx.core.outcome import UserError
from ryx.core.registry import Context
from ryx.work import facts, scheduler

MAX_CHAT_BYTES = 64 * 1024


def build(ctx: Context, name: str, env: Mapping[str, str]) -> Provider:
    timeout = ctx.config.get("ai", "timeout_seconds")
    if name == brains.MESH:
        return mesh_help.MeshBrain(ctx.paths, timeout)
    if name.startswith(accounts.PREFIX):
        mine = accounts.get(ctx.paths, name)
        fresh = (lambda: logins.current_key(ctx.paths, mine.name)) if mine.until else None
        return Compat(mine, timeout, lambda: accounts.spend(ctx.paths, mine), fresh)
    saved = colab.load(ctx.paths) if name == "colab" else None
    account = grok.load(ctx.paths) if name == "grok" else None

    def spend() -> None:
        if account is not None:
            grok.spend(ctx.paths, account.daily)

    return adapters.build(name, ctx.config.values["ai"], env, saved, account, spend)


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


def check_share(provider: Provider, share: bool, how: str = "acrescente --share") -> None:
    if provider.external and not share:
        paid = provider.name in ("claude", "grok") or provider.name.startswith(accounts.PREFIX)
        cost = " e pode gastar a sua conta" if paid else ""
        raise UserError(
            f"{provider.name} manda o pedido para fora do aparelho{cost}; se quiser, {how}"
        )


def trim(history: list[dict[str, str]]) -> bool:
    """Tira as trocas mais antigas até caber; a pergunta atual, a última, sempre fica."""
    cut = False
    while len(history) > 1 and sum(len(m["content"].encode()) for m in history) > MAX_CHAT_BYTES:
        del history[:2]
        cut = True
    return cut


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
    check_share(provider, share, "marque que o pedido pode sair do aparelho")
    check_device(ctx, provider, heavy, "marque que pode rodar modelo aqui")
    if providers.GENERATE not in provider.supports:
        return provider.propose(text)
    if providers.CHAT in provider.supports:
        sent = [dict(message) for message in history]
        trim(sent)
        return provider.chat(sent, provider.default_tokens, system or SYSTEM)
    if isinstance(provider, ClaudeCode):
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
