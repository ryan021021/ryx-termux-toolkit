"""Agentes, bots e a conversa com a IA."""

from __future__ import annotations

import secrets
import shutil
import threading
from dataclasses import asdict

from ryx.ai import agents, grok, providers, templates
from ryx.core.outcome import UserError
from ryx.core.paths import agent_files
from ryx.core.registry import Context
from ryx.dashboard.service import readings
from ryx.dashboard.service.base import Base
from ryx.dashboard.service.readings import KNOWN_ERRORS, Section


class Helpers(Base):
    def agents_state(self) -> Section:
        ctx, flags = self._module("agents")
        items = agents.overview(ctx.paths)
        texts = [[entry.pop("text", "") for entry in item["history"]] for item in items]
        found = readings.clean(
            {
                "items": items,
                "service": self._states(ctx, flags).get(agents.SERVICE),
                "templates": [
                    {"id": key, **asdict(item), "sources": list(item.sources)}
                    for key, item in templates.TEMPLATES.items()
                ],
                "events": agents.EVENTS,
                "files": self._agent_files(ctx),
                "folder": str(agent_files(ctx.paths)),
                # Procurar programa em cada pasta do PATH demora onde ele passa por disco lento.
                "tools": self._cached("tools", lambda: {"items": templates.tools(shutil.which)})[
                    "items"
                ],
            }
        )
        for item, said in zip(found["items"], texts, strict=True):
            for entry, text in zip(item["history"], said, strict=True):
                entry["text"] = readings.clean_text(str(text))
        return found

    @staticmethod
    def _agent_files(ctx: Context) -> list[str]:
        try:
            names = [x.name for x in agent_files(ctx.paths).iterdir() if x.is_file()]
        except OSError:
            return []
        return sorted(name for name in names if agents.FILE_RE.fullmatch(name))[:100]

    def bots_state(self) -> Section:
        from ryx.ai import bot, personas

        ctx, flags = self._module("bot")
        brain, account = bot.load_ai(ctx.paths), grok.load(ctx.paths)
        return readings.clean(
            {
                "configured": bot.load(ctx.paths) is not None,
                "items": personas.overview(ctx.paths),
                "styles": [
                    {"id": key, "name": item.name, "about": item.about}
                    for key, item in personas.STYLES.items()
                ],
                "pairing": self._pairing,
                "service": self._states(ctx, flags).get("bot"),
                "brain": brain["adapter"] if brain else None,
                "daily": brain["daily"] if brain else None,
                "grok": {
                    "model": account.model,
                    "daily": account.daily,
                    "today": grok.used_today(ctx.paths),
                }
                if account
                else None,
            }
        )

    def bots_connect(self, name: str, token: str) -> Section:
        """Confere o token e espera a pessoa abrir o endereço. `controle` é o que manda no servidor.

        O token vem no corpo do pedido e não volta em resposta nenhuma.
        """
        from ryx.ai import bot, personas
        from ryx.ai.telegram import TelegramError

        ctx, _flags = self._module("bot")
        control = name == "controle"
        if not control:
            personas.refuse_new(ctx.paths, name)
        with self._entering:
            if self._pairing and self._pairing["state"] == "WAITING":
                raise UserError("já tem um bot esperando você abrir o Telegram")
            try:
                api, username = personas.identify(token.strip())
            except TelegramError as exc:
                raise UserError(str(exc)) from None
            code = secrets.token_urlsafe(12)
            waiting: Section = {
                "name": name,
                "username": username,
                "url": f"https://t.me/{username}?start={code}",
                "state": "WAITING",
                "detail": "",
            }
            self._pairing = waiting

        def pair() -> None:
            try:
                owner = bot.pair(api, code)
                if control:
                    bot.save(ctx.paths, token.strip(), owner, username)
                else:
                    personas.add(ctx.paths, name, token.strip(), owner, username)
                waiting["state"] = "DONE"
                api.send(owner, "Pronto, reconheci você." + (f"\n\n{bot.HELP}" * control))
            except (*KNOWN_ERRORS, TelegramError) as exc:
                if waiting["state"] != "DONE":
                    waiting.update(state="FAILED", detail=str(exc))
            except Exception as exc:
                ctx.logger.error("painel: bot não ligou (%s)", type(exc).__name__)
                waiting.update(state="FAILED", detail="erro interno")

        threading.Thread(target=pair, daemon=True).start()
        return readings.clean(waiting)

    def ask(self, adapter: str, text: str, share: bool, heavy: bool) -> Section:
        ctx, flags = self.settings()
        if not flags.get("ai", False):
            raise UserError("módulo ai desligado em modules.toml")
        providers.check_prompt(text)
        self.chat.send(ctx, self._env, adapter, text, share, heavy)
        return self.conversation()

    def conversation(self) -> Section:
        found = self.chat.state()
        for item in found["messages"]:  # a resposta tem várias linhas; `clean` as juntaria
            item["text"] = readings.clean_text(item["text"])
        return found
