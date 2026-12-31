"""As contas de IA: ligar com chave, entrar pelo site do provedor e ver o uso."""

from __future__ import annotations

import secrets
import time
from concurrent.futures import ThreadPoolExecutor

from ryx.ai import accounts, logins, signin
from ryx.ai.providers import ProviderError
from ryx.core.outcome import UserError
from ryx.dashboard.service import readings
from ryx.dashboard.service.base import Base
from ryx.dashboard.service.readings import Section

MAX_MODELS = 400  # numa resposta


class Accounts(Base):
    def accounts_state(self) -> Section:
        ctx, _flags = self._module("accounts")
        used = accounts.used_today(ctx.paths)

        def look() -> Section:
            # Cada um é um programa de verdade, de até 3 s no celular; poucos por vez pela memória.
            with ThreadPoolExecutor(3) as crew:
                states = list(crew.map(signin.program_state, accounts.PROGRAMS))
            return {
                "items": [
                    {
                        "command": key,
                        "name": item.name,
                        "state": state,
                        "device": item.device,
                        "code": bool(item.code),
                        "login": f"ryx accounts login {key} --apply --yes" if item.login else None,
                    }
                    for (key, item), state in zip(accounts.PROGRAMS.items(), states, strict=True)
                ]
            }

        programs = self._cached("programs", look)
        return readings.clean(
            {
                "items": [
                    {
                        "name": item.name,
                        "brain": item.brain,
                        "provider": item.provider,
                        "service": accounts.PROVIDERS[item.provider].name,
                        "url": item.url,
                        "local": item.local,
                        "model": item.model,
                        "max_tokens": item.max_tokens,
                        "daily": item.daily,
                        "today": used.get(item.name, 0),
                        "expired": accounts.expired(item, time.time()),
                    }
                    for item in accounts.load(ctx.paths).values()
                ],
                "providers": [
                    {
                        "id": item.id,
                        "name": item.name,
                        "about": item.about,
                        "login": item.login,
                        "keys": item.keys,
                        "local": item.url.startswith("http://"),
                        "custom": not item.url,
                    }
                    for item in accounts.PROVIDERS.values()
                ],
                "programs": programs["items"],
            }
        )

    def accounts_connect(self, provider: str, name: str, url: str, key: str, model: str) -> Section:
        """Liga com a chave da pessoa, provando pela lista de modelos. A chave não volta.

        Sem modelo grátis nem escolhido, devolve a lista e não grava nada: gastar é escolha dela.
        """
        ctx, _flags = self._module("accounts")
        draft = accounts.draft(provider, name, url, key)
        try:
            account, _found = signin.pick(draft, model)
        except signin.ModelNeeded as exc:
            return readings.clean({"done": False, "models": exc.models[:MAX_MODELS]})
        accounts.save(ctx.paths, account)
        ctx.logger.info("painel: conta %s ligada", account.name)
        return readings.clean({"done": True, "brain": account.brain, "model": account.model})

    def accounts_login(self, provider: str, name: str, callback: str, app: bool) -> Section:
        """O endereço do provedor para a pessoa abrir. Um login por vez, por dez minutos.

        `app` diz se o painel está dentro do app: aí o site abre no navegador, que não tem a sessão.
        """
        ctx, _flags = self._module("accounts")
        accounts.draft(provider, name, key="x" * 8)
        try:
            login = logins.open_login(provider, callback)
        except ProviderError as exc:
            raise UserError(str(exc)) from exc
        with self._entering:
            self._login = (login, name, self._clock() + accounts.LOGIN_S, app)
        ctx.logger.info("painel: login direto aberto")
        return {"url": login.url}

    def accounts_finish(self, state: str, code: str, issuer: str) -> bool:
        """A volta do provedor. O `state` vale uma vez, e sem ele nada é trocado. Diz se foi do app.

        `issuer` é quem assina a volta, nos serviços que assinam (RFC 9207).
        """
        ctx, _flags = self._module("accounts")
        with self._entering:
            waiting, now = self._login, self._clock()
            known = waiting is not None and secrets.compare_digest(
                state.encode("utf-8", "replace"), waiting[0].state.encode("ascii")
            )
            if waiting is None or not known or now > waiting[2]:
                raise UserError("esse login venceu ou não começou aqui; entre de novo pelo painel")
            self._login = None
        if accounts.DOORS[waiting[0].provider].issuer not in ("", issuer):
            raise UserError("a volta do login não veio de quem devia: entre de novo")
        signin.finish(ctx, waiting[0], code, waiting[1])
        return waiting[3]
