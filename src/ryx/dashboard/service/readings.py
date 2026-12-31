"""As leituras do painel: uma função por seção, tirada da mesma fonte que o comando da CLI usa.

O que não foi medido sai como `None`, e a tela escreve "desconhecido". Nada aqui chama par pela rede
nem modelo de IA.
"""

from __future__ import annotations

import argparse
import os
import shutil
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ryx.ai import accounts, adapters, brains, colab, grok, mesh_help, providers
from ryx.ai.providers import ProviderError
from ryx.core import capabilities
from ryx.core.commands import build_parser
from ryx.core.config import AI_ADAPTERS, ConfigError
from ryx.core.logger import redact
from ryx.core.outcome import UserError, worst
from ryx.core.permissions import Risk
from ryx.core.platform import Shared, run_status
from ryx.core.profiles import PROFILES
from ryx.core.registry import Context, build_registry
from ryx.core.state import StateError
from ryx.core.text import printable, uncolor
from ryx.host import phones
from ryx.host.backup import list_backups
from ryx.network import access, mesh_tasks, pairing
from ryx.network.errors import MeshError
from ryx.network.identity import load_identity
from ryx.network.mesh_tasks import open_queue
from ryx.ops import doctor, routines
from ryx.work import scheduler
from ryx.work.facts import measure_facts
from ryx.work.kinds import TaskError, describe_args
from ryx.work.taskqueue import QUEUED, RUNNING

LIST_LIMIT = 100
LOG_TAIL_BYTES = 64 * 1024
LOG_LINES = 50
LOG_LINE_CHARS = 2000
KNOWN_ERRORS = (UserError, ConfigError, StateError, TaskError, MeshError, ProviderError)
Section = dict[str, Any]


def clean(value: Any) -> Any:
    """Mascara segredo e tira caractere de controle de todo texto, em qualquer nível."""
    if isinstance(value, str):
        # Antes de tirar as cores, que podem levar a primeira letra de "senha="; antes do corte de
        # tamanho; e depois da troca dos caracteres de controle.
        value = uncolor(redact(value))
        return redact(printable(redact(value)))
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
        "powers": mesh_tasks.powers(peer_id, peer),
        "via": peer.get("via"),
        "enters": access.receives(peer),
    }


def _queued_from(ctx: Context, peer_id: str, kind: str) -> int | None:
    try:
        found = open_queue(ctx.paths).list_tasks()
    except StateError:
        return None
    return sum(
        task["state"] == QUEUED
        and task["kind"] == kind
        and (task.get("origin") or {}).get("peer") == peer_id
        for task in found
    )


def _lapsed(ctx: Context, peer_id: str, peer: Mapping[str, Any]) -> list[Section]:
    """Liberação gravada que `granted` não aceita mais: só a pessoa pode liberar de novo."""
    grants = peer.get("grants", {})
    if peer["state"] != "AUTHORIZED":
        return []
    if not isinstance(grants, dict):
        raise MeshError(f"liberações do par {peer_id} com formato inválido")
    known = mesh_tasks.grantable()
    valid = {*mesh_tasks.granted(peer_id, peer), *mesh_tasks.powers(peer_id, peer)}
    return [
        {
            "peer": peer_id,
            "name": peer["name"],
            "kind": kind,
            "can_renew": kind in known,
            "queued": _queued_from(ctx, peer_id, kind),
        }
        for kind in sorted(set(grants) - valid - {mesh_tasks.HELP})
    ]


def read_mesh(ctx: Context) -> Section:
    identity = load_identity(ctx.paths)
    peers = pairing.load_peers(ctx.paths)
    return {
        "node_id": identity.node_id if identity else None,
        "fingerprint": identity.key.fingerprint if identity else None,
        "peers": [_peer(ctx, peer_id, peers[peer_id]) for peer_id in sorted(peers)],
        "waiting": [
            item for peer_id in sorted(peers) for item in _lapsed(ctx, peer_id, peers[peer_id])
        ],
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
    try:
        saved = colab.load(ctx.paths) if name == "colab" else None
    except UserError:  # arquivo estragado: aparece como não configurado, sem derrubar a seção
        saved = None
    try:
        account = grok.load(ctx.paths) if name == "grok" else None
    except UserError:
        account = None
    provider = adapters.build(name, settings, env, saved, account)
    # Só estes casos respondem sem abrir conexão nem processo.
    offline = (
        name == "rules"
        or (name == "colab" and saved is None)
        or (name == "grok" and account is None)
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


def _quiet(read: Callable[[], list[Any]]) -> tuple[list[Any], str]:
    """Um arquivo estragado (mesh, contas) não esconde as outras IAs: vira aviso na linha dele."""
    try:
        return read(), ""
    except KNOWN_ERRORS as exc:
        return [], str(exc)


def read_ai(ctx: Context, env: Mapping[str, str]) -> Section:
    chosen, waiting = ctx.config.get("ai", "adapter"), "o painel não testa conta sozinho"
    ready, broken = _quiet(lambda: mesh_help.helpers(ctx.paths))
    mine, unread = _quiet(lambda: list(accounts.load(ctx.paths).values()))
    others: list[Section] = [
        {
            "name": brains.MESH,
            "label": brains.label(brains.MESH),
            "chosen": chosen == brains.MESH,
            "external": True,
            "state": None if ready else providers.UNAVAILABLE,
            "detail": broken or "responde com a IA de outro aparelho seu",
        }
    ]
    if unread:
        others.append(
            {
                "name": "contas",
                "label": "Suas contas",
                "chosen": False,
                "external": True,
                "state": providers.CONFIGURATION_REQUIRED,
                "detail": unread,
            }
        )
    for item in mine:
        others.append(
            {
                "name": item.brain,
                "label": f"{item.name}: {item.model}",
                "chosen": chosen == item.brain,
                "external": not item.local,
                "state": None,
                "detail": waiting,
            }
        )
    built_in = [{**_adapter(ctx, name, env), "label": brains.label(name)} for name in AI_ADAPTERS]
    return {"adapters": [*others, *built_in]}


def read_phone(ctx: Context) -> Section:
    """Que celular é este e o que nele pode derrubar o servidor."""
    if not ctx.platform.is_termux:
        return {"name": None, "checks": []}
    found = phones.look(ctx.platform)
    return {
        "name": " ".join(x for x in (found.brand, found.model) if x) or None,
        "chip": found.chip,
        "android": found.android,
        "checks": [
            {"name": c.name, "ok": c.status == "ok", "detail": c.detail, "how": c.fix}
            for c in phones.checks(found)
        ],
    }


def read_modules(flags: dict[str, bool]) -> Section:
    """O mesmo que `ryx modules`."""
    return {
        "items": [
            {"name": spec.name, "summary": spec.summary, "enabled": enabled}
            for spec, enabled in build_registry(flags).specs()
        ]
    }


def read_commands(flags: dict[str, bool]) -> Section:
    """Tudo o que `ryx` aceita com os módulos ligados agora, tirado do próprio parser."""
    items: list[Section] = []

    def walk(parser: argparse.ArgumentParser, name: str, text: str | None) -> None:
        groups = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        if not groups:
            items.append({"command": name, "help": text})
        for group in groups:
            helps = {choice.dest: choice.help for choice in group._choices_actions}
            for word, child in group.choices.items():
                walk(child, f"{name} {word}", helps.get(word) or text)

    walk(build_parser(build_registry(flags)), "ryx", None)
    return {"items": items}


def read_policy(ctx: Context, measured: Section, ai_enabled: bool) -> Section:
    """Limites que o agendador aplica agora, já apertados em aparelho de pouca memória."""
    # O perfil vem da config de agora; a medida guardada pode ter até MEASURE_TTL_S segundos.
    profile = ctx.config.get("worker", "profile")
    facts = scheduler.read_facts({**measured, "profile": profile})
    limits = scheduler.limits(facts)
    if limits is None:
        raise UserError("perfil do nó desconhecido")
    return {
        "profile": facts.profile,
        "limits": asdict(limits),
        "tightened": (
            None if facts.mem_total_mb is None else limits != PROFILES[facts.profile or ""]
        ),
        "mobile": facts.mobile,
        "ai_enabled": ai_enabled,
        "ai_max_usd": ctx.config.get("ai", "claude_max_usd"),
    }


def refusal(ctx: Context, routine: routines.Routine) -> str | None:
    """Por que `ryx automation run` recusaria a rotina agora, antes de olhar --apply."""
    try:
        routines.refuse_now(ctx, routine)
    except UserError as exc:
        return str(exc)
    return None


def routine(routine: routines.Routine, refusal: str | None) -> Section:
    budget = routine.budget
    return {
        "name": routine.name,
        "summary": routine.summary,
        "enabled": budget.enabled,
        "refusal": refusal,
        "max_attempts": budget.max_attempts,
        "cooldown_seconds": budget.cooldown_seconds,
        "max_runtime_seconds": budget.max_runtime_seconds,
        "require_charging": budget.require_charging,
        "allow_cellular_data": budget.allow_cellular_data,
        "uses_network": routine.uses_network,
        # Rotina sensível pede --yes mesmo sem o orçamento exigir: vale o que a CLI faz.
        "needs_yes": routines.effective_risk(routine) is Risk.SENSITIVE,
    }


def read_platform(ctx: Context) -> Section:
    """O que `ryx info` detectou. Texto vazio quer dizer que o sistema não respondeu."""
    info = ctx.platform
    return {
        "system": info.system or None,
        "machine": info.machine or None,
        "python": info.python or None,
        "min_python": ".".join(str(part) for part in capabilities.MIN_PYTHON),
        "is_termux": info.is_termux,
        "termux_version": info.termux_version,
        "android_release": info.android_release,
        "android_sdk": info.android_sdk,
    }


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


def read_backups(ctx: Context) -> Section:
    """O mesmo que `ryx backup list`, com tamanho e data de cada arquivo."""
    items = []
    for archive in reversed(list_backups(ctx.paths)):
        info = archive.stat()
        at = datetime.fromtimestamp(info.st_mtime, UTC).isoformat(timespec="seconds")
        items.append({"name": archive.name, "bytes": info.st_size, "at": at})
    return {"items": items, "keep": ctx.config.get("backup", "keep")}


def image_kind(data: bytes) -> tuple[str, str] | None:
    """(extensão, tipo) pelos primeiros bytes; o nome do arquivo não prova nada. SVG não entra."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


_ask = Shared(lambda command: run_status(command, 10.0))  # a bateria já levou 4 s num A15


def measure(ctx: Context) -> Section:
    """O mesmo que `ryx doctor --json`."""
    checks = doctor.run_checks(ctx)
    found = capabilities.collect(ctx.platform.is_termux, status=_ask)
    now = capabilities.utcnow()
    node_state, severity = doctor.determine_node_state(checks, found, now=now)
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
    folder = ctx.paths.state_dir
    termux = ctx.platform.is_termux
    return measure_facts(termux, profile, folder, None, shutil.which, _ask).as_dict()


def read_node(ctx: Context, measured: Section) -> Section:
    try:
        open_tasks = open_queue(ctx.paths).open_count()
    except StateError:
        open_tasks = None
    return {**measured, "open_tasks": open_tasks}


def clean_text(text: str) -> str:
    """Como `clean`, mas o texto de várias linhas continua com elas."""
    return "\n".join(clean(line) for line in redact(uncolor(redact(text))).split("\n"))
