"""Login direto nos serviços que aceitam programa de terceiro, sem segredo do programa (ADR-0020).

A pessoa entra no site do serviço e volta para o painel com um código, que vale uma vez. Chave que
vence logo é renovada aqui, por um processo de cada vez: usar de novo o que já foi trocado faz o
serviço encerrar o login inteiro.
"""

from __future__ import annotations

import http.client
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ryx.ai import accounts
from ryx.ai.accounts import DOORS, Account, Grant, Login
from ryx.ai.adapters.compat import Compat
from ryx.ai.adapters.llama import LlamaServer
from ryx.ai.providers import PROBE_TIMEOUT_S, ProviderError
from ryx.core.locks import LockBusy, exclusive
from ryx.core.outcome import UserError
from ryx.core.paths import Paths

MARGIN_S = 60  # renova antes de vencer, para a pergunta não chegar lá com a chave morta
WAIT_S = 30.0


class Desk(LlamaServer):
    """O endereço de login de um serviço. Uma tentativa só; a resposta de erro não é repetida."""

    def __init__(self, url: str, who: str, form: bool = True) -> None:
        super().__init__(url, PROBE_TIMEOUT_S * 4)
        self.who, self.form = who, form

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        where = urlsplit(self._url)
        secure = where.scheme == "https"
        kind = http.client.HTTPSConnection if secure else http.client.HTTPConnection
        connection = kind(where.hostname or "", where.port, timeout=timeout)
        try:
            connection.connect()
        except OSError as exc:  # nada saiu daqui: dá para tentar de novo sem medo
            raise ProviderError("offline", f"não alcancei o {self.who}: veja a internet") from exc
        return connection

    def ask(self, body: Mapping[str, Any]) -> dict[str, Any]:
        status, data = self._request("POST", urlsplit(self._url).path, dict(body), self._timeout)
        if status in (http.client.OK, http.client.CREATED) and isinstance(data, dict):
            return data
        if status == http.client.TOO_MANY_REQUESTS:
            raise ProviderError("rate_limit", f"o {self.who} pediu para esperar", True)
        raise ProviderError("auth", f"o {self.who} não aceitou esse login: entre de novo")


def open_login(
    provider: str, callback: str = "", limit_usd: int = accounts.DEFAULT_LIMIT_USD
) -> Login:
    """O endereço que a pessoa abre. Onde o serviço pede, registra antes este aparelho."""
    door, client = DOORS.get(provider), ""
    if door is not None and door.register and callback:
        asked = {
            "client_name": accounts.KEY_LABEL,
            "redirect_uris": [callback],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }
        found = Desk(door.register, accounts.PROVIDERS[provider].name, form=False).ask(asked)
        client = found.get("client_id")
        if not isinstance(client, str) or not accounts.CLIENT_RE.fullmatch(client):
            raise ProviderError("bad_response", "o serviço não aceitou registrar este aparelho")
    return accounts.start_login(provider, callback, limit_usd, client)


def trade(login: Login, code: str, now: Callable[[], float] = time.time) -> Grant:
    """O código pela chave. Código que falhou não é repetido."""
    body, found = accounts.exchange_body(login, code), accounts.PROVIDERS[login.provider]
    if DOORS[login.provider].shows_code:
        blank = accounts.draft(login.provider, key="x" * 8)
        return Grant(Compat(blank, PROBE_TIMEOUT_S).trade_code(body))
    try:
        return accounts.read_grant(
            Desk(DOORS[login.provider].token, found.name).ask(body), int(now())
        )
    except ProviderError as exc:
        if exc.code == "auth":
            why = "o código venceu ou já foi usado: entre de novo"
            raise ProviderError("auth", why) from exc
        raise


def _lock(paths: Paths, name: str) -> Path:
    return paths.state_dir / f"contas-renova-{name}.lock"


def current_key(paths: Paths, name: str, now: Callable[[], float] = time.time) -> str:
    """A chave que vale agora. Só mexe na rede quando ela está para vencer."""
    again = f"o login da conta {name} venceu: entre de novo pelo painel, em IA"

    def alive(account: Account) -> bool:
        return not account.until or account.until - MARGIN_S > now()

    account = accounts.get(paths, name)
    if alive(account):
        return account.key
    if not account.renew:
        if account.until > now():
            return account.key
        raise ProviderError("auth", again)
    try:
        with exclusive(_lock(paths, name), WAIT_S):
            account = accounts.get(paths, name)
            if alive(account):  # outro processo renovou enquanto este esperava
                return account.key
            if not account.renew:
                raise ProviderError("auth", again)
            who = accounts.PROVIDERS[account.provider].name
            body = {
                "grant_type": "refresh_token",
                "refresh_token": account.renew,
                "client_id": account.client,
            }
            try:
                data = Desk(DOORS[account.provider].token, who).ask(body)
                grant = accounts.read_grant(data, int(now()))
            except (ProviderError, UserError) as exc:
                # Nestes dois nada foi trocado. Em qualquer outro pode ter sido: não repete.
                if getattr(exc, "code", "") in ("offline", "rate_limit"):
                    raise
                accounts.renewed(paths, name, account.renew, None)
                raise ProviderError("auth", again) from exc
            accounts.renewed(paths, name, account.renew, grant)
            return grant.key
    except LockBusy as exc:
        raise ProviderError("unavailable", "outro pedido está renovando o login", True) from exc
    except UserError as exc:  # a conta saiu daqui, ou o arquivo dela estragou
        raise ProviderError("auth", str(exc)) from exc
    except OSError as exc:
        why = f"não consegui gravar o login renovado ({type(exc).__name__})"
        raise ProviderError("failed", why) from exc
