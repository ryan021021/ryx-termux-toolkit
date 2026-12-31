"""O que toda parte do serviço usa: configuração, módulo ligado e medida guardada."""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import replace

from ryx.ai import accounts
from ryx.core.config import ConfigError
from ryx.core.outcome import UserError
from ryx.core.registry import Context
from ryx.core.settings import load_settings
from ryx.dashboard.service import jobs
from ryx.dashboard.service.chat import Chat
from ryx.dashboard.service.readings import KNOWN_ERRORS, Section
from ryx.host import hosting
from ryx.network import joining

STALE_S = 900  # mais velha que isso, a medida não aparece nem por um instante
MEASURE_TTL_S = 15  # as sondas abrem processos: abas e recargas seguidas usam a mesma medida
PULSES = 720  # uma hora, de 5 em 5 s


class Base:
    def __init__(
        self,
        ctx: Context,
        env: Mapping[str, str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ctx = ctx
        self._env = os.environ if env is None else env
        self._clock = clock
        self._measuring = threading.Lock()
        self._acting = threading.Lock()
        self._measured: dict[str, tuple[float, Section]] = {}
        self._pulsing = threading.Lock()
        self._pulse: Section | None = None
        self._last: tuple[float, list[Section]] | None = None
        self._history: deque[Section] = deque(maxlen=PULSES)
        self.jobs = jobs.Jobs(self._env, ctx.paths.home)
        self.chat = Chat()
        self._entering = threading.Lock()
        self._login: tuple[accounts.Login, str, float, bool] | None = None
        self._pairing: Section | None = None
        self._joining: joining.Joining | None = None
        self.lasting = False  # painel que fica no ar: a última medida sai já, a nova vem por trás
        self._behind: set[str] = set()

    def _settings(self) -> tuple[Context, dict[str, bool], str | None]:
        try:
            config, flags, error = load_settings(self.ctx.paths, self._env)
        except ConfigError as exc:  # modules.toml inválido: a CLI não roda comando nenhum
            config, flags, error = self.ctx.config, {}, str(exc)
        return replace(self.ctx, config=config, config_error=error), flags, error

    def settings(self) -> tuple[Context, dict[str, bool]]:
        ctx, flags, error = self._settings()
        if error:
            raise UserError(error)
        return ctx, flags

    def _module(self, name: str) -> tuple[Context, dict[str, bool]]:
        ctx, flags = self.settings()
        if not flags.get(name, False):
            raise UserError(f"módulo {name} desligado em modules.toml")
        return ctx, flags

    def _server_ctx(self) -> Context:
        ctx, flags, error = self._settings()
        if error:
            raise UserError(error)
        if not flags.get("server", False):
            raise UserError("módulo server desligado em modules.toml")
        return ctx

    def _states(self, ctx: Context, flags: Mapping[str, bool]) -> dict[str, str]:
        """Estado de cada serviço; vazio onde não há supervisor ou o módulo está desligado."""
        if not flags.get("server", False):
            return {}
        try:
            unit = hosting.runit(ctx)
            return {item.name: item.state for item in unit.list()} if unit.installed else {}
        except KNOWN_ERRORS:
            return {}

    def _older(self, name: str, read: Callable[[], Section]) -> Section | None:
        """A medida vencida há pouco, com a nova já a caminho. None: é preciso esperar."""
        taken = self._measured.get(name)
        if not self.lasting or taken is None:
            return None
        age = self._clock() - taken[0]
        if not MEASURE_TTL_S < age <= STALE_S:
            return None
        if name not in self._behind:
            self._behind.add(name)

            def renew() -> None:
                try:
                    self._cached(name, read, wait=True)
                finally:
                    self._behind.discard(name)

            threading.Thread(target=renew, daemon=True).start()
        return taken[1]

    def _cached(self, name: str, read: Callable[[], Section], wait: bool = False) -> Section:
        older = None if wait else self._older(name, read)
        if older is not None:
            return older
        with self._measuring:
            taken = self._measured.get(name)
            if taken is None or self._clock() - taken[0] > MEASURE_TTL_S:
                taken = (self._clock(), read())
                self._measured[name] = taken
            return taken[1]

    def _read(self, read: Callable[[], Section]) -> Section:
        """Uma seção ilegível não derruba as outras, e nunca aparece como vazia."""
        try:
            return {"status": "ok", **read()}
        except KNOWN_ERRORS as exc:
            return {"status": "error", "detail": str(exc)}
        except Exception as exc:  # arquivo mexido à mão, com um campo a menos, por exemplo
            self.ctx.logger.warning("painel: seção ilegível (%s)", type(exc).__name__)
            return {"status": "error", "detail": "dado com formato inesperado"}
