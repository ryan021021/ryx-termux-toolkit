"""Entrar numa conta de IA: testar a chave, escolher o modelo e terminar o login."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ryx.ai import accounts, logins, providers
from ryx.ai.accounts import Account
from ryx.ai.adapters.compat import Compat
from ryx.ai.providers import ProviderError
from ryx.core.outcome import UserError
from ryx.core.platform import run_status
from ryx.core.registry import Context
from ryx.core.text import printable


class ModelNeeded(UserError):
    """A conta vale, mas não tem modelo grátis para escolher sozinho: a pessoa decide."""

    def __init__(self, found: list[dict[str, Any]]) -> None:
        self.models = found
        some = ", ".join(item["id"] for item in found[:8]) or "nenhum"
        super().__init__(f"escolha o modelo com --model; alguns desta conta: {some}")


def client(account: Account, timeout_s: float = providers.PROBE_TIMEOUT_S) -> Compat:
    return Compat(account, timeout_s)


def ready(ctx: Context, account: Account) -> Account:
    """A conta com a chave que vale agora."""
    if not account.until:
        return account
    return replace(account, key=logins.current_key(ctx.paths, account.name))


def pick(account: Account, wanted: str = "") -> tuple[Account, list[dict[str, Any]]]:
    """Prova a conta pela lista de modelos e escolhe um: o pedido, ou o primeiro grátis."""
    try:
        found = client(account).models()
    except ProviderError as exc:
        if wanted and exc.code == "failed":  # serviço sem lista: vale o nome que a pessoa deu
            return accounts.check(replace(account, model=wanted)), []
        raise UserError(f"não consegui ligar: {exc}") from exc
    names = [item["id"] for item in found]
    if wanted and names and wanted not in names:
        raise UserError(f"essa conta não oferece {printable(wanted, 160)}")
    chosen = wanted or next((item["id"] for item in found if item["free"]), "")
    if not chosen and len(names) == 1:
        chosen = names[0]
    if not chosen:
        raise ModelNeeded(found)
    return accounts.check(replace(account, model=chosen)), found


def program_state(
    command: str,
    which: Callable[[str], str | None] = shutil.which,
    status: Callable[[list[str]], tuple[int, str] | None] = run_status,
) -> str:
    """AUTHENTICATED só se o próprio programa disser que sim; o resto do que ele diz não sai."""
    found, path = accounts.PROGRAMS[command], which(command)
    if path is None:
        return providers.UNAVAILABLE
    if not found.status:
        return "NOT_VERIFIED"
    result = status([path, *found.status])
    if result is None:
        return "NOT_VERIFIED"
    return providers.AUTHENTICATED if result[0] == 0 else providers.AUTHENTICATION_REQUIRED


def finish(ctx: Context, login: accounts.Login, code: str, name: str) -> Account:
    """Troca o código pela chave, escolhe o modelo e guarda. Usado aqui e no painel.

    Quem entra de novo continua com o modelo e os tetos que tinha. Sem modelo grátis, vale o de
    entrada do serviço: o teto de gasto a pessoa acabou de marcar no site dele.
    """
    blank = accounts.draft(login.provider, name, key="x" * 8)
    old = accounts.load(ctx.paths).get(blank.name)
    if old is not None and old.provider == login.provider:
        blank = replace(blank, model=old.model, max_tokens=old.max_tokens, daily=old.daily)
    try:
        grant = logins.trade(login, code)
        account = replace(
            blank, key=grant.key, renew=grant.renew, until=grant.until, client=login.client
        )
        found = client(account).models()
    except ProviderError as exc:
        raise UserError(str(exc)) from exc
    names = [item["id"] for item in found]
    first = accounts.PROVIDERS[login.provider].first
    free = [item["id"] for item in found if item["free"]]
    chosen = next((x for x in (blank.model, first, *free, *names) if x in names), "")
    if not chosen:
        raise UserError("a conta respondeu sem nenhum modelo: entre de novo mais tarde")
    account = replace(account, model=chosen)
    accounts.save(ctx.paths, account)
    ctx.logger.info("conta %s ligada por login direto", account.name)
    return account
