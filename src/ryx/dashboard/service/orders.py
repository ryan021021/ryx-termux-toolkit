"""As ordens da pessoa: ação da lista, serviço e tarefa. Simula, devolve o plano e só então faz."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import replace

from ryx import __version__
from ryx.core.outcome import UserError
from ryx.core.permissions import Plan
from ryx.dashboard.service import actions, jobs, readings
from ryx.dashboard.service.base import Base
from ryx.dashboard.service.readings import LOG_LINE_CHARS, Section
from ryx.host import hosting, services
from ryx.network.mesh_tasks import open_queue
from ryx.ops import queue
from ryx.work.taskqueue import QUEUED

SERVICE_LOG_LINES = 200


class Orders(Base):
    def actions(self) -> Section:
        ctx, flags = self.settings()
        return readings.clean({"items": actions.catalogue(ctx, flags)})

    def run_action(self, name: str, fields: Mapping[str, str], plan: str | None) -> Section:
        """Leitura roda na hora; ação que grava simula, e só grava com o plano dessa simulação."""
        ctx, flags = self.settings()
        argv = actions.build(ctx, flags, name, fields)
        action = actions.ACTIONS[name]
        if plan is not None and not action.writes:
            raise UserError("essa ação não precisa de confirmação")
        job = self.jobs.start(action, argv, plan)
        if plan is not None:
            ctx.logger.info("painel: ação %s confirmada", name)
        return self.job(job.id)

    def job(self, job_id: str) -> Section:
        found = self.jobs.get(job_id)
        link = found.pop("link", None)  # já conferido letra por letra; limpar cortaria o fim
        if found["action"] in actions.LOGINS and found["state"] == jobs.DONE:
            self._measured.pop("programs", None)  # a tela já mostra a conta ligada
        return {**readings.clean(found), "link": link}

    def job_list(self) -> Section:
        return readings.clean({"items": self.jobs.list()})

    def service_states(self) -> list[services.ServiceInfo]:
        """Só o estado de cada serviço, sem medir o resto do aparelho. Para quem olha sempre."""
        unit = hosting.runit(self._server_ctx())
        return unit.list() if unit.installed else []

    def service_log(self, name: str) -> Section:
        """O mesmo que `ryx server logs`."""
        lines = hosting.runit(self._server_ctx()).tail(name, SERVICE_LOG_LINES)
        return readings.clean(
            {"exists": lines is not None, "lines": [x[:LOG_LINE_CHARS] for x in lines or []]}
        )

    def service_action(self, name: str, action: str, plan: str | None) -> Section:
        """Como `cancel`: simula, devolve o hash e só faz se o serviço continua como estava.

        Quem decide e quem faz é `server.act`, a função de `ryx server start` e das outras ações.
        """
        ctx = self._server_ctx()
        with self._acting:  # duas abas não mandam ordens cruzadas ao mesmo serviço
            found = hosting.runit(ctx).info(name)
            # O pid de quem está caindo muda o tempo todo e não quer dizer nada.
            pid = found.pid if found.state == services.RUNNING else None
            target = f"{name} {found.state} {pid} {found.enabled}"
            digest = Plan(f"server.{action}", (name,), target, __version__).digest()
            if plan is not None and plan != digest:
                raise UserError("o serviço mudou depois da simulação: nada foi feito")
            lines: list[str] = []
            apply = plan is not None
            # Confirmar na tela, com o hash do plano, é o `--apply --yes` da CLI.
            hosting.act(replace(ctx, out=lines.append), name, action, apply=apply, yes=apply)
        warning = hosting.action_warning(name, action, found.enabled)
        return readings.clean(
            {"applied": apply, "plan": digest, "lines": lines, "warning": warning}
        )

    def cancel(self, task_id: str, plan: str | None) -> Section:
        """Sem `plan`, simula e devolve o hash do plano; com ele, cancela se nada mudou.

        Quem decide e quem grava é `ryx tasks cancel`: a mesma função, com o mesmo `decide`.
        """
        ctx, flags, error = self._settings()
        if error:
            raise UserError(error)
        if not flags.get("tasks", False):
            raise UserError("módulo tasks desligado em modules.toml")
        task = open_queue(ctx.paths).get(task_id)
        target = f"{task_id} {task['state']} {task['updated_at']}"
        digest = Plan("tasks.cancel", (task_id,), target, __version__).digest()
        if task["state"] != QUEUED:
            raise UserError(f"só cancela tarefa na fila; estado atual: {task['state']}")
        if plan is not None and plan != digest:
            raise UserError("a tarefa mudou depois da simulação: nada foi feito")
        lines: list[str] = []
        apply = plan is not None
        args = argparse.Namespace(action="cancel", id=task_id, apply=apply, yes=False)
        queue.cancel(args, replace(ctx, out=lines.append))
        if apply:
            ctx.logger.info("painel: tarefa %s cancelada", task_id)
        return readings.clean({"applied": apply, "plan": digest, "lines": lines})
