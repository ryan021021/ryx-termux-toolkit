"""O que o painel mostra e a única coisa que ele faz (ADR-0012).

- Cada seção vem da mesma função que o comando da CLI usa. O que não foi medido sai como `None`, e a
  tela escreve "desconhecido".
- Nada aqui chama par pela rede nem modelo de IA: presença é a última resposta já anotada, e o
  adaptador que só dá para conferir abrindo conexão ou processo fica desconhecido.
- Config e módulos são relidos a cada pedido, como a CLI faz: módulo desligado ou config inválida
  fecham a seção e a ação, como fecham o comando.
- Todo texto que sai passa por `clean`: sem segredo conhecido, sem caractere de controle.
"""

from __future__ import annotations

import argparse
import os
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from ryx import __version__, capabilities, mesh, mesh_tasks, providers

# O painel precisa ler a config e os módulos exatamente como a CLI lê.
from ryx.cli import _load as load_settings
from ryx.config import AI_ADAPTERS, ConfigError
from ryx.facts import measure_facts
from ryx.logger import redact
from ryx.modules import UserError, diagnostics, tasks, worst
from ryx.permissions import Plan
from ryx.providers import ProviderError
from ryx.registry import Context
from ryx.state import StateError
from ryx.taskqueue import QUEUED, RUNNING, TaskError, describe_args, open_queue

LIST_LIMIT = 100
LOG_TAIL_BYTES = 64 * 1024
LOG_LINES = 50
LOG_LINE_CHARS = 2000
MEASURE_TTL_S = 15  # as sondas abrem processos: abas e recargas seguidas usam a mesma medida
KNOWN_ERRORS = (UserError, ConfigError, StateError, TaskError, mesh.MeshError, ProviderError)

Section = dict[str, Any]


def clean(value: Any) -> Any:
    """Mascara segredo e tira caractere de controle de todo texto, em qualquer nível."""
    if isinstance(value, str):
        # Duas vezes: antes do corte de tamanho e depois da troca dos caracteres de controle.
        return redact(mesh.printable(redact(value)))
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(item) for item in value]
    return value


def _expired(moment: object, now: datetime) -> bool:
    return isinstance(moment, str) and datetime.fromisoformat(moment) < now


def _task(task: Mapping[str, Any], now: datetime) -> Section:
    return {
        "id": task["id"],
        "state": task["state"],
        "kind": task["kind"],
        "input": describe_args(task["args"]),  # nunca o conteúdo, só o tamanho ou o caminho
        "attempts": task["attempts"],
        "max_attempts": task["max_attempts"],
        "created_at": task["created_at"],
        "updated_at": task["updated_at"],
        "lease_expired": task["state"] == RUNNING and _expired(task["lease_until"], now),
        "origin": (task.get("origin") or {}).get("peer"),
        "error": task["error"],
        "has_result": bool(task["result"]),
        "can_cancel": task["state"] == QUEUED,
        "history": [
            {"at": step["at"], "from": step["from"], "to": step["to"], "why": step["why"]}
            for step in task["history"]
        ],
    }


def read_tasks(ctx: Context) -> Section:
    found = open_queue(ctx.paths).list_tasks()
    now = capabilities.utcnow()
    return {
        "total": len(found),
        "counts": Counter(task["state"] for task in found),
        "items": [_task(task, now) for task in reversed(found[-LIST_LIMIT:])],
    }


def _peer(ctx: Context, peer_id: str, peer: Mapping[str, Any]) -> Section:
    endpoint = peer.get("endpoint")
    presence, age = mesh_tasks.presence(ctx.paths, peer_id)
    authorized = peer["state"] == "AUTHORIZED"
    return {
        "id": peer_id,
        "name": peer["name"],
        "state": peer["state"],
        "fingerprint": peer.get("fingerprint"),
        "address": f"{endpoint['host']}:{endpoint['port']}" if endpoint else None,
        "presence": None if presence == mesh_tasks.UNKNOWN else presence,
        "seen_seconds_ago": age,
        "grants": mesh_tasks.granted(peer_id, peer) if authorized else [],
    }


def read_mesh(ctx: Context) -> Section:
    identity = mesh.load_identity(ctx.paths)
    peers = mesh.load_peers(ctx.paths)
    return {
        "node_id": identity.node_id if identity else None,
        "fingerprint": identity.key.fingerprint if identity else None,
        "peers": [_peer(ctx, peer_id, peers[peer_id]) for peer_id in sorted(peers)],
    }


def read_outbox(ctx: Context) -> Section:
    found = mesh_tasks.load_outbox(ctx.paths)
    items = [
        {
            "key": item["key"],
            "state": item["state"],
            "kind": item["kind"],
            "input": describe_args(item["args"]),
            "peer": item["peer"],
            "attempts": item["attempts"],
            "max_attempts": mesh_tasks.OUTBOX_MAX_ATTEMPTS,
            "created_at": item.get("created_at"),
            "expires_at": item["expires_at"],
            "error": item.get("error"),
            "has_result": bool(item.get("result")),
        }
        for item in reversed(found[-LIST_LIMIT:])
    ]
    return {
        "total": len(found),
        "counts": Counter(item["state"] for item in found),
        "items": items,
    }


def _adapter(ctx: Context, name: str, env: Mapping[str, str]) -> Section:
    keys = ("llama_url", "timeout_seconds", "claude_max_usd")
    settings = {key: ctx.config.get("ai", key) for key in keys}
    provider = providers.build(name, settings, env)
    # Só estes três casos respondem sem abrir conexão nem processo.
    offline = (
        name == "rules"
        or (name == "llama" and not settings["llama_url"])
        or (name == "claude" and settings["claude_max_usd"] <= 0)
    )
    status = provider.probe() if offline else None
    return {
        "name": name,
        "chosen": name == ctx.config.get("ai", "adapter"),
        "external": provider.external,
        "state": status.state if status else None,
        "detail": status.detail if status else "o painel não testa adaptador; use ryx ai status",
    }


def read_ai(ctx: Context, env: Mapping[str, str]) -> Section:
    return {"adapters": [_adapter(ctx, name, env) for name in AI_ADAPTERS]}


def read_log(path: Path) -> Section:
    """Fim do `ryx.log`, se existir. Ele só é gravado com RYX_LOG_FILE=1."""
    if not path.is_file():
        return {"exists": False, "lines": []}
    with path.open("rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        start = max(0, size - LOG_TAIL_BYTES)
        handle.seek(start)
        text = handle.read(LOG_TAIL_BYTES).decode("utf-8", "replace")
    lines = text.splitlines()
    if start:
        lines = lines[1:]  # a primeira veio cortada, e o corte pode esconder um segredo da máscara
    return {"exists": True, "lines": [line[:LOG_LINE_CHARS] for line in lines[-LOG_LINES:]]}


def measure(ctx: Context) -> Section:
    """O mesmo que `ryx doctor --json`."""
    checks = diagnostics.run_checks(ctx)
    found = capabilities.collect(ctx.platform.is_termux)
    now = capabilities.utcnow()
    node_state, severity = diagnostics.determine_node_state(checks, found, now=now)
    return {
        "measured_at": now.isoformat(timespec="seconds"),
        "result": worst(checks),
        "node_state": node_state,
        "severity": severity,
        "checks": [dict(check.__dict__) for check in checks],
        "capabilities": [cap.as_dict(now) for cap in found],
    }


def measure_node(ctx: Context) -> Section:
    """O mesmo que `ryx scheduler facts`, menos a contagem da fila, que `read_node` lê na hora."""
    profile = ctx.config.get("worker", "profile")
    return measure_facts(ctx.platform.is_termux, profile, ctx.paths.state_dir, None).as_dict()


def read_node(ctx: Context, measured: Section) -> Section:
    try:
        open_tasks = open_queue(ctx.paths).open_count()
    except StateError:
        open_tasks = None
    return {**measured, "open_tasks": open_tasks}


class Service:
    """Junta as leituras e guarda a permissão da CLI. Usado por várias threads."""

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
        self._measured: dict[str, tuple[float, Section]] = {}

    def _settings(self) -> tuple[Context, dict[str, bool], str | None]:
        try:
            config, flags, error = load_settings(self.ctx.paths, self._env)
        except ConfigError as exc:  # modules.toml inválido: a CLI não roda comando nenhum
            config, flags, error = self.ctx.config, {}, str(exc)
        return replace(self.ctx, config=config, config_error=error), flags, error

    def _cached(self, name: str, read: Callable[[], Section]) -> Section:
        with self._measuring:
            taken = self._measured.get(name)
            if taken is None or self._clock() - taken[0] > MEASURE_TTL_S:
                taken = (self._clock(), read())
                self._measured[name] = taken
            return taken[1]

    def snapshot(self) -> Section:
        ctx, flags, error = self._settings()

        def section(module: str, read: Callable[[], Section]) -> Section:
            if error and module != "diagnostics":  # com config inválida, só o doctor roda
                return {"status": "error", "detail": error}
            if not flags.get(module, bool(error)):
                return {"status": "off", "detail": f"módulo {module} desligado em modules.toml"}
            return self._read(read)

        found = {
            "version": __version__,
            "system": ctx.platform.system,
            "is_termux": ctx.platform.is_termux,
            "health": section("diagnostics", lambda: self._cached("health", lambda: measure(ctx))),
            "node": section(
                "scheduler",
                lambda: read_node(ctx, self._cached("node", lambda: measure_node(ctx))),
            ),
            "tasks": section("tasks", lambda: read_tasks(ctx)),
            "mesh": section("node", lambda: read_mesh(ctx)),
            "outbox": section("node", lambda: read_outbox(ctx)),
            "ai": section("ai", lambda: read_ai(ctx, self._env)),
            "log": self._read(lambda: read_log(ctx.paths.log_file)),
        }
        return clean(found)

    def _read(self, read: Callable[[], Section]) -> Section:
        """Uma seção ilegível não derruba as outras, e nunca aparece como vazia."""
        try:
            return {"status": "ok", **read()}
        except KNOWN_ERRORS as exc:
            return {"status": "error", "detail": str(exc)}
        except Exception as exc:  # arquivo mexido à mão, com um campo a menos, por exemplo
            self.ctx.logger.warning("painel: seção ilegível (%s)", type(exc).__name__)
            return {"status": "error", "detail": "dado com formato inesperado"}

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
        tasks.run(args, replace(ctx, out=lines.append))
        if apply:
            ctx.logger.info("painel: tarefa %s cancelada", task_id)
        return clean({"applied": apply, "plan": digest, "lines": lines})
