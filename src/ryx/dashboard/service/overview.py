"""A tela de início: uma foto de tudo e a leitura rápida, de poucos em poucos segundos."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from pathlib import Path

from ryx import __version__
from ryx.ai import accounts, agents, mesh_help
from ryx.core import capabilities
from ryx.core.registry import Context
from ryx.dashboard.service import gates, readings
from ryx.dashboard.service.base import Base
from ryx.dashboard.service.readings import Section
from ryx.host import processes, services, upkeep
from ryx.ops import routines, summary
from ryx.shop import store
from ryx.work import journal

PULSE_MIN_S = 1.5  # abas juntas dividem a mesma leitura rápida
TOP_PROCESSES = 40


class Overview(Base):
    def warm(self) -> None:
        """Mede antes de alguém abrir."""
        self.lasting = True
        threading.Thread(target=self.snapshot, daemon=True).start()

    def close(self) -> None:
        self.jobs.close()
        self.chat.clear()

    def snapshot(self) -> Section:
        ctx, flags, error = self._settings()

        def section(module: str, read: Callable[[], Section]) -> Section:
            if error and module != "diagnostics":  # com config inválida, só o doctor roda
                return {"status": "error", "detail": error}
            if not flags.get(module, bool(error)):
                return {"status": "off", "detail": f"módulo {module} desligado em modules.toml"}
            return self._read(read)

        def always(problem: str | None, read: Callable[[], Section]) -> Section:
            return {"status": "error", "detail": problem} if problem else self._read(read)

        def node() -> Section:
            return self._cached("node", lambda: readings.measure_node(ctx))

        found = {
            "version": __version__,
            "system": ctx.platform.system,
            "is_termux": ctx.platform.is_termux,
            "health": section(
                "diagnostics", lambda: self._cached("health", lambda: readings.measure(ctx))
            ),
            "server": section("server", lambda: summary.overview(ctx)),
            "node": section("scheduler", lambda: readings.read_node(ctx, node())),
            "phone": section(
                "server", lambda: self._cached("phone", lambda: readings.read_phone(ctx))
            ),
            "tasks": section("tasks", lambda: readings.read_tasks(ctx)),
            "mesh": section("node", lambda: readings.read_mesh(ctx)),
            "outbox": section("node", lambda: readings.read_outbox(ctx)),
            "ai": section("ai", lambda: readings.read_ai(ctx, self._env)),
            # `ryx modules` responde com config.toml inválido; só modules.toml inválido o derruba.
            "modules": always(None if flags else error, lambda: readings.read_modules(flags)),
            "policy": always(error, lambda: readings.read_policy(ctx, node(), flags["ai"])),
            "routines": section("automation", lambda: self._routines(ctx)),
            "platform": section("diagnostics", lambda: readings.read_platform(ctx)),
            "gates": always(error, lambda: gates.read_gates(ctx, flags)),
            "log": self._read(lambda: readings.read_log(ctx.paths.log_file)),
            "backups": always(error, lambda: readings.read_backups(ctx)),
            "hub": always(error, lambda: self._hub(ctx)),
        }
        found["renewing"] = bool(self._behind)  # a tela pergunta de novo logo
        return readings.clean(found)

    def _routines(self, ctx: Context) -> Section:
        items = []
        for routine in routines.ROUTINES.values():

            def ask(routine: routines.Routine = routine) -> Section:
                return {"refusal": readings.refusal(ctx, routine)}

            # Medir a tomada abre processo; o resto (pausa, desligada) é lido na hora.
            slow = routine.budget.require_charging
            found = self._cached(f"routine {routine.name}", ask) if slow else ask()
            items.append(readings.routine(routine, found["refusal"]))
        return {"items": items}

    def _hub(self, ctx: Context) -> Section:
        """Só contagens de arquivos daqui, para a abertura."""
        from ryx.ai import bot, personas

        found = agents.load(ctx.paths)
        return {
            "apps": len(store.APPS),
            "agents": len(found),
            "agents_on": sum(item["enabled"] for item in found.values()),
            "bot": bot.load(ctx.paths) is not None,
            "bots": len(personas.load(ctx.paths)),
            "crew": [{"name": k, "on": item["enabled"]} for k, item in found.items()],
            "personas": [
                {"name": k, "on": item["enabled"]} for k, item in personas.load(ctx.paths).items()
            ],
            "accounts": len(accounts.load(ctx.paths)),
            "helpers": [item.as_dict() for item in mesh_help.helpers(ctx.paths)],
        }

    def commands(self) -> Section:
        """Catálogo para a busca. Só leitura: o painel copia o comando, não roda."""
        _ctx, flags, _error = self._settings()
        return readings.clean(readings.read_commands(flags))

    def pulse(self) -> Section:
        """Memória, processador e processos, só de /proc: barato o bastante para poucos segundos.

        O processador é o dos processos que dá para ver; no Android, só os do Termux.
        """
        with self._pulsing:
            now = self._clock()
            if self._pulse is not None and self._last and now - self._last[0] < PULSE_MIN_S:
                return self._pulse
            found = processes.read()
            each: dict[int, float] = {}
            cpu = None
            if found is not None and self._last is not None:
                elapsed = max(0.001, now - self._last[0])
                each, cpu = processes.usage(self._last[1], found, elapsed, os.cpu_count() or 1)
            meminfo = capabilities.READABLE["proc.meminfo"]
            point = {
                "at": capabilities.utcnow().isoformat(timespec="milliseconds"),
                "memory_free_mb": capabilities.read_mem_available_mb(meminfo),
                "memory_total_mb": capabilities.read_mem_total_mb(meminfo),
                "cpu_percent": None if cpu is None else round(cpu, 1),
            }
            self._history.append(point)
            items = [
                {
                    **item,
                    "cpu_percent": round(each[item["pid"]], 1) if item["pid"] in each else None,
                }
                for item in found or []
            ]
            items.sort(key=lambda item: (-(item["cpu_percent"] or 0), -item["memory_mb"]))
            uses = self._service_use(items)
            self._last = (now, found or [])
            self._pulse = readings.clean(
                {
                    **point,
                    "only_termux": self.ctx.platform.is_termux,
                    "processes": None if found is None else items[:TOP_PROCESSES],
                    "process_count": None if found is None else len(items),
                    "services": uses,
                }
            )
            return self._pulse

    def _service_use(self, items: list[Section]) -> Section:
        """Memória e processador de cada serviço, com tudo o que ele abriu."""
        prefix = self.ctx.platform.prefix
        if not (self.ctx.platform.is_termux and prefix and items):
            return {}
        each = {item["pid"]: item for item in items}
        found = processes.trees(items, services.Runit(Path(prefix)).pids())
        return {
            name: {
                "memory_mb": round(sum(each[pid]["memory_mb"] for pid in pids), 1),
                "cpu_percent": round(sum(each[pid]["cpu_percent"] or 0 for pid in pids), 1),
            }
            for name, pids in found.items()
            if pids
        }

    def history(self) -> list[Section]:
        with self._pulsing:
            return list(self._history)

    def measures(self) -> Section:
        """As medidas das últimas 24 horas, que a guarda grava a cada cinco minutos."""
        ctx = self._server_ctx()
        return {
            "rows": journal.samples(ctx.paths, 24),
            "every": journal.SAMPLE_S,
            "nightly": upkeep.nightly(ctx.paths),
        }
