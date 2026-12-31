"""O que o painel mostra e o que ele faz (ADR-0012 e ADR-0014). Usado pela página e pela tela do
terminal: cancelar tarefa, mandar em serviço já cadastrado, rodar uma ação da lista de
`panel_actions` e conversar com a IA. Cadastrar programa novo só pela CLI.

- Cada seção vem da mesma função que o comando da CLI usa. O que não foi medido sai como `None`, e a
  tela escreve "desconhecido".
- Abrir o painel não chama par pela rede nem modelo de IA; só uma ação ou pergunta da pessoa chama.
  Presença é a última resposta já anotada, e o adaptador que só dá para conferir abrindo conexão ou
  processo fica desconhecido.
- Config e módulos são relidos a cada pedido, como a CLI faz: módulo desligado ou config inválida
  fecham a seção e a ação, como fecham o comando.
- Todo texto que sai passa por `clean`: sem segredo conhecido, sem caractere de controle.
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import signal
import tempfile
import threading
import time
from collections import Counter, deque
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ryx import __version__
from ryx.ai import accounts, agents, brains, colab, grok, logins, providers
from ryx.ai.providers import ProviderError

# O painel precisa ler a config e os módulos exatamente como a CLI lê.
from ryx.cli import _load as load_settings
from ryx.cli import build_parser
from ryx.core import capabilities, locks
from ryx.core.config import AI_ADAPTERS, ConfigError
from ryx.core.logger import redact
from ryx.core.outcome import UserError, worst
from ryx.core.paths import Paths
from ryx.core.permissions import Plan, Risk
from ryx.core.platform import Shared, run_status
from ryx.core.registry import Context, build_registry
from ryx.core.state import StateError
from ryx.core.text import uncolor
from ryx.dashboard import panel_actions
from ryx.dashboard.panel_chat import Chat
from ryx.host import appdata, boot, files, phones, processes, projects, services, upkeep
from ryx.host.backup import list_backups
from ryx.modules import accounts as accounts_cli
from ryx.modules import automation, diagnostics, server, tasks
from ryx.network import joining, mesh, mesh_help, mesh_tasks
from ryx.shop import outside, repos, sources, store
from ryx.work import journal, scheduler
from ryx.work.facts import measure_facts
from ryx.work.taskqueue import QUEUED, RUNNING, TaskError, describe_args, open_queue

LIST_LIMIT = 100
LOG_TAIL_BYTES = 64 * 1024
LOG_LINES = 50
LOG_LINE_CHARS = 2000
SERVICE_LOG_LINES = 200
STALE_S = 900  # mais velha que isso, a medida não aparece nem por um instante
MEASURE_TTL_S = 15  # as sondas abrem processos: abas e recargas seguidas usam a mesma medida
PULSE_MIN_S = 1.5  # abas juntas dividem a mesma leitura rápida
PULSES = 720  # uma hora, de 5 em 5 s
TOP_PROCESSES = 40
MAX_BACKGROUND_BYTES = 4 * 1024 * 1024
MAX_MODELS = 400  # numa resposta
DEFAULT_BACKGROUND = Path(__file__).parents[1] / "static" / "fundo.webp"
KNOWN_ERRORS = (UserError, ConfigError, StateError, TaskError, mesh.MeshError, ProviderError)

Section = dict[str, Any]


def clean(value: Any) -> Any:
    """Mascara segredo e tira caractere de controle de todo texto, em qualquer nível."""
    if isinstance(value, str):
        value = uncolor(value)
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
        "powers": mesh_tasks.powers(peer_id, peer),
        "via": peer.get("via"),
        "enters": mesh.receives(peer),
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
        raise mesh.MeshError(f"liberações do par {peer_id} com formato inválido")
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
    identity = mesh.load_identity(ctx.paths)
    peers = mesh.load_peers(ctx.paths)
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
    provider = providers.build(name, settings, env, saved, account)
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
            None
            if facts.mem_total_mb is None
            else limits != scheduler.PROFILES[facts.profile or ""]
        ),
        "mobile": facts.mobile,
        "ai_enabled": ai_enabled,
        "ai_max_usd": ctx.config.get("ai", "claude_max_usd"),
    }


def _refusal(ctx: Context, routine: automation.Routine) -> str | None:
    """Por que `ryx automation run` recusaria a rotina agora, antes de olhar --apply."""
    try:
        automation.refuse_now(ctx, routine)
    except UserError as exc:
        return str(exc)
    return None


def _routine(routine: automation.Routine, refusal: str | None) -> Section:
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
        "needs_yes": automation._effective_risk(routine) is Risk.SENSITIVE,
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


def _boot_gate(ctx: Context) -> tuple[bool, str]:
    """Pergunta à simulação de `ryx automation boot install`, que não grava nem abre processo."""
    args = argparse.Namespace(action="boot", boot_action="install", apply=False, yes=False)
    try:
        automation.run(args, replace(ctx, out=lambda _line: None))
    except UserError as exc:
        return False, str(exc)
    return True, f"script do Termux:Boot: {boot.inspect(ctx.paths.home)}"


def _packages_gate(ctx: Context) -> tuple[bool, str]:
    if ctx.platform.is_termux and shutil.which("pkg") is not None:
        return True, "comando pkg encontrado"
    return False, "só funciona no Termux, com o comando pkg"


def _server_gate(ctx: Context) -> tuple[bool, str]:
    try:
        server.runit(ctx).require()
    except UserError as exc:
        return False, str(exc)
    return True, "supervisor runit encontrado"


def _time_limit_gate(_ctx: Context) -> tuple[bool, str]:
    if hasattr(signal, "SIGALRM"):
        return True, "rotina que passa do tempo é interrompida"
    return False, "sem SIGALRM neste sistema: a rotina roda sem limite de tempo"


def _lock_gate(_ctx: Context) -> tuple[bool, str]:
    if locks.KERNEL_LOCK:
        return True, "a trava some junto com o processo que morrer"
    return False, "sem flock neste sistema: trava de processo morto precisa ser apagada à mão"


# (nome na tela, módulo dono, quem responde)
GATES: tuple[tuple[str, str | None, Callable[[Context], tuple[bool, str]]], ...] = (
    ("Rodar a fila ao ligar o aparelho", "automation", _boot_gate),
    ("Instalar pacotes", "packages", _packages_gate),
    ("Manter serviços de pé", "server", _server_gate),
    ("Limite de tempo das rotinas", "automation", _time_limit_gate),
    ("Trava da fila à prova de queda", None, _lock_gate),
)


def read_gates(ctx: Context, flags: Mapping[str, bool]) -> Section:
    """O que este sistema libera ou bloqueia, pelas mesmas condições que os comandos conferem."""
    items = []
    for name, module, ask in GATES:
        enabled = module is None or flags.get(module, False)
        ok, detail = ask(ctx) if enabled else (None, f"módulo {module} desligado em modules.toml")
        items.append({"name": name, "enabled": enabled, "ok": ok, "detail": detail})
    return {"items": items}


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
    checks = diagnostics.run_checks(ctx)
    found = capabilities.collect(ctx.platform.is_termux, status=_ask)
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
    return "\n".join(clean(line) for line in redact(uncolor(text)).split("\n"))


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
        self._acting = threading.Lock()
        self._measured: dict[str, tuple[float, Section]] = {}
        self._pulsing = threading.Lock()
        self._pulse: Section | None = None
        self._last: tuple[float, list[Section]] | None = None
        self._history: deque[Section] = deque(maxlen=PULSES)
        self.jobs = panel_actions.Jobs(self._env, ctx.paths.home)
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

    def warm(self) -> None:
        """Mede antes de alguém abrir."""
        self.lasting = True
        threading.Thread(target=self.snapshot, daemon=True).start()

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
            return self._cached("node", lambda: measure_node(ctx))

        found = {
            "version": __version__,
            "system": ctx.platform.system,
            "is_termux": ctx.platform.is_termux,
            "health": section("diagnostics", lambda: self._cached("health", lambda: measure(ctx))),
            "server": section("server", lambda: server.overview(ctx)),
            "node": section("scheduler", lambda: read_node(ctx, node())),
            "phone": section("server", lambda: self._cached("phone", lambda: read_phone(ctx))),
            "tasks": section("tasks", lambda: read_tasks(ctx)),
            "mesh": section("node", lambda: read_mesh(ctx)),
            "outbox": section("node", lambda: read_outbox(ctx)),
            "ai": section("ai", lambda: read_ai(ctx, self._env)),
            # `ryx modules` responde com config.toml inválido; só modules.toml inválido o derruba.
            "modules": always(None if flags else error, lambda: read_modules(flags)),
            "policy": always(error, lambda: read_policy(ctx, node(), flags["ai"])),
            "routines": section("automation", lambda: self._routines(ctx)),
            "platform": section("diagnostics", lambda: read_platform(ctx)),
            "gates": always(error, lambda: read_gates(ctx, flags)),
            "log": self._read(lambda: read_log(ctx.paths.log_file)),
            "backups": always(error, lambda: read_backups(ctx)),
            "hub": always(error, lambda: self._hub(ctx)),
        }
        found["renewing"] = bool(self._behind)  # a tela pergunta de novo logo
        return clean(found)

    def close(self) -> None:
        self.jobs.close()
        self.chat.clear()

    # ---- leitura rápida ------------------------------------------------------------------------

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
            self._pulse = clean(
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

    # ---- ações da lista ------------------------------------------------------------------------

    def settings(self) -> tuple[Context, dict[str, bool]]:
        ctx, flags, error = self._settings()
        if error:
            raise UserError(error)
        return ctx, flags

    def actions(self) -> Section:
        ctx, flags = self.settings()
        return clean({"items": panel_actions.catalogue(ctx, flags)})

    def run_action(self, name: str, fields: Mapping[str, str], plan: str | None) -> Section:
        """Leitura roda na hora; ação que grava simula, e só grava com o plano dessa simulação."""
        ctx, flags = self.settings()
        argv = panel_actions.build(ctx, flags, name, fields)
        action = panel_actions.ACTIONS[name]
        if plan is not None and not action.writes:
            raise UserError("essa ação não precisa de confirmação")
        job = self.jobs.start(action, argv, plan)
        if plan is not None:
            ctx.logger.info("painel: ação %s confirmada", name)
        return self.job(job.id)

    def job(self, job_id: str) -> Section:
        found = self.jobs.get(job_id)
        link = found.pop("link", None)  # já conferido letra por letra; limpar cortaria o fim
        if found["action"] in panel_actions.LOGINS and found["state"] == panel_actions.DONE:
            self._measured.pop("programs", None)  # a tela já mostra a conta ligada
        return {**clean(found), "link": link}

    def job_list(self) -> Section:
        return clean({"items": self.jobs.list()})

    # ---- conversa ------------------------------------------------------------------------------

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
            item["text"] = clean_text(item["text"])
        return found

    # ---- loja, agentes e bots ------------------------------------------------------------------

    def _module(self, name: str) -> tuple[Context, dict[str, bool]]:
        ctx, flags = self.settings()
        if not flags.get(name, False):
            raise UserError(f"módulo {name} desligado em modules.toml")
        return ctx, flags

    def _states(self, ctx: Context, flags: Mapping[str, bool]) -> dict[str, str]:
        """Estado de cada serviço; vazio onde não há supervisor ou o módulo está desligado."""
        if not flags.get("server", False):
            return {}
        try:
            unit = server.runit(ctx)
            return {item.name: item.state for item in unit.list()} if unit.installed else {}
        except KNOWN_ERRORS:
            return {}

    def store_state(self) -> Section:
        ctx, flags = self._module("store")
        installed, late = store.Store().installed(), store.programs(ctx.paths)
        if installed is not None:
            installed |= set(late)
        ports = store.ports(ctx.paths)
        states = self._states(ctx, flags)
        items = store.overview(installed, states, late, ports)
        ready = shutil.which("pkg") is not None
        return clean(
            {
                "items": items,
                "kits": store.kits(installed, states),
                "ready": ready,
                "auto": upkeep.nightly(ctx.paths, upkeep.UPDATE)["on"],
            }
        )

    def store_info(self, name: str) -> Section:
        ctx, _flags = self._module("store")
        app = store.CATALOGUE.get(name) or store.by_package(name)
        if app is not None and app.outside:
            item = app.outside
            found: dict[str, Any] = {
                "version": item.version, "about": app.about, "keeper": None, "site": item.site,
                "mb": app.mb, "download_mb": None, "depends": [], "tried": item.day,
            }  # fmt: skip
        else:
            found = store.Store().info(store.package_name(name))
        if app is not None and app.web is not None:
            found["data"] = {
                **appdata.overview(ctx.paths, app.id),
                "secret": (appdata.data(ctx.paths, app.id) / store.SECRET).is_file(),
            }
        return clean(found)

    def store_updates(self) -> Section:
        """Monta a atualização sem baixar nada. Fica guardada um tempo: o apt demora no celular."""
        ctx, _flags = self._module("store")

        def read() -> Section:
            found = store.Store().updates()
            rows = [{"name": n, "from": a, "to": b} for n, a, b in found.versions]
            for app_id, why in store.programs(ctx.paths).items():
                if why:
                    app = store.CATALOGUE[app_id]
                    new = app.outside.version if app.outside else None
                    old = outside.version(ctx.paths, app_id)
                    rows.append({"name": app.name, "from": old, "to": new})
            return {"items": rows, "adds": list(found.adds), "drops": list(found.drops)}

        return clean(self._cached("updates", read))

    def store_search(
        self, text: str, source: str = "", subject: str = "", page: str = ""
    ) -> Section:
        """Navega ou procura na lista que o aparelho já baixou: não abre conexão."""
        self._module("store")
        text, shop, prefix = text.strip(), store.Store(), Path(store.prefix())
        if text and not store.QUERY_RE.fullmatch(text):
            raise UserError("busque por letras, números, espaço, +, . ou -")
        if source and source not in sources.CATALOGUE:
            raise UserError("fonte desconhecida")
        everything = sources.packages(prefix)
        if not everything:  # sem a lista em texto, só o apt sabe procurar
            rows = shop.search(text) if text else []
            everything = [sources.Package(name, about, None, "termux", "") for name, about in rows]
        at = int(page) if page.isascii() and page.isdecimal() and len(page) < 5 else 0
        found, have = sources.browse(everything, text, source, subject, at), shop.installed()
        found["items"] = [
            {
                "id": item.name,
                "about": item.about,
                "mb": item.mb,
                "from": sources.CATALOGUE[item.source].name,
                "installed": None if have is None else item.name in have,
            }
            for item in found["items"]
        ]
        return clean({**found, "page": at, "sources": sources.overview(prefix)})

    def agents_state(self) -> Section:
        ctx, flags = self._module("agents")
        items = agents.overview(ctx.paths)
        texts = [[entry.pop("text", "") for entry in item["history"]] for item in items]
        found = clean(
            {
                "items": items,
                "service": self._states(ctx, flags).get(agents.SERVICE),
                "templates": [
                    {"id": key, **asdict(item), "sources": list(item.sources)}
                    for key, item in agents.TEMPLATES.items()
                ],
                "events": agents.EVENTS,
                "files": self._agent_files(ctx),
                "folder": str(agents.folder(ctx.paths)),
                # Procurar programa em cada pasta do PATH demora onde ele passa por disco lento.
                "tools": self._cached("tools", lambda: {"items": agents.tools(shutil.which)})[
                    "items"
                ],
            }
        )
        for item, said in zip(found["items"], texts, strict=True):
            for entry, text in zip(item["history"], said, strict=True):
                entry["text"] = clean_text(str(text))
        return found

    @staticmethod
    def _agent_files(ctx: Context) -> list[str]:
        try:
            names = [x.name for x in agents.folder(ctx.paths).iterdir() if x.is_file()]
        except OSError:
            return []
        return sorted(name for name in names if agents.FILE_RE.fullmatch(name))[:100]

    # ---- arquivos, projetos e histórico --------------------------------------------------------

    def _files(self) -> Paths:
        return self._module("files")[0].paths

    def files_state(self) -> Section:
        return clean(files.overview(self._files()))

    def files_list(self, shelf: str, path: str) -> Section:
        return files.listing(self._files(), shelf, path)

    def files_read(self, shelf: str, path: str) -> Section:
        """O texto vai como está: mascarar aqui gravaria a máscara por cima do original."""
        return files.read_text(self._files(), shelf, path)

    def files_open(self, shelf: str, path: str) -> tuple[Any, int, str]:
        return files.download(self._files(), shelf, path)

    def files_receive(
        self, shelf: str, path: str, size: int, read: Callable[[int], bytes]
    ) -> Section:
        return files.receive(self._files(), shelf, path, size, read)

    def files_save(self, shelf: str, path: str, text: str, base: str) -> Section:
        return files.save_text(self._files(), shelf, path, text, base)

    def files_make(self, shelf: str, path: str) -> Section:
        files.make_folder(self._files(), shelf, path)
        return {"done": True}

    def files_move(self, shelf: str, path: str, target: str) -> Section:
        files.move(self._files(), shelf, path, target)
        return {"done": True}

    def files_trash(self, shelf: str, path: str) -> Section:
        return {"id": files.trash(self._files(), shelf, path)}

    def files_restore(self, shelf: str, ident: str) -> Section:
        return {"path": files.restore(self._files(), shelf, ident)}

    def projects_state(self) -> Section:
        ctx, flags = self._module("projects")
        states = self._states(ctx, flags)
        items = [
            {
                **x,
                "state": states.get(x["service"]),
                # `localhost`, e não 127.0.0.1: o projeto aberto não recebe o cookie do painel.
                "url": f"http://localhost:{x['port']}" if x["web"] else None,
            }
            for x in projects.overview(ctx.paths)
        ]
        return clean({"items": items, "folder": str(ctx.paths.home / "ryx-projetos"),
                      "clones": repos.overview(ctx.paths)})  # fmt: skip

    def repo_search(self, text: str) -> Section:
        """Pergunta ao GitHub. Só quando a pessoa toca em buscar."""
        ctx, _flags = self._module("projects")
        have = {item["source"] for item in repos.overview(ctx.paths)}
        return clean({"items": [{**x, "have": x["url"] in have} for x in repos.search(text)]})

    def measures(self) -> Section:
        """As medidas das últimas 24 horas, que a guarda grava a cada cinco minutos."""
        ctx = self._server_ctx()
        return {
            "rows": journal.samples(ctx.paths, 24),
            "every": journal.SAMPLE_S,
            "nightly": upkeep.nightly(ctx.paths),
        }

    # ---- contas de IA --------------------------------------------------------------------------

    def accounts_state(self) -> Section:
        ctx, _flags = self._module("accounts")
        used = accounts.used_today(ctx.paths)

        def look() -> Section:
            # Cada um é um programa de verdade, de até 3 s no celular; poucos por vez pela memória.
            with ThreadPoolExecutor(3) as crew:
                states = list(crew.map(accounts_cli.program_state, accounts.PROGRAMS))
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
        return clean(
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
            account, _found = accounts_cli.pick(draft, model)
        except accounts_cli.ModelNeeded as exc:
            return clean({"done": False, "models": exc.models[:MAX_MODELS]})
        accounts.save(ctx.paths, account)
        ctx.logger.info("painel: conta %s ligada", account.name)
        return clean({"done": True, "brain": account.brain, "model": account.model})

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
        accounts_cli.finish(ctx, waiting[0], code, waiting[1])
        return waiting[3]

    # ---- bots ----------------------------------------------------------------------------------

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
        return clean(waiting)

    def _join(self) -> joining.Joining:
        ctx, _flags = self._module("node")
        with self._entering:
            if self._joining is None:
                self._joining = joining.Joining(ctx)
            return self._joining

    def mesh_invite(self) -> Section:
        """Abre um convite na rede. O código só existe na memória e só vai para esta sessão."""
        return clean(self._join().show())

    def mesh_answer(self, word: str) -> Section:
        return clean(self._join().answer(word))

    def mesh_enter(self, code: str) -> Section:
        return clean(self._join().enter(code))

    def mesh_scan(self, code: str) -> Section:
        """O código da tela do computador, lido pela câmera ou digitado."""
        return clean(self._join().scan(code))

    def mesh_join(self) -> Section:
        return clean(self._join().state())

    def bots_state(self) -> Section:
        from ryx.ai import bot, personas

        ctx, flags = self._module("bot")
        brain, account = bot.load_ai(ctx.paths), grok.load(ctx.paths)
        return clean(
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

    # ---- imagem de fundo -----------------------------------------------------------------------

    def _backgrounds(self) -> list[Path]:
        folder = self.ctx.paths.config_dir
        return [folder / f"painel-fundo.{kind}" for kind in ("webp", "jpg", "png")]

    def background(self) -> tuple[bytes, str] | None:
        """A imagem que a pessoa escolheu, se for mesmo uma imagem; senão, o Kraken do ryx."""
        for path in (*self._backgrounds(), DEFAULT_BACKGROUND):
            try:
                if not path.is_file() or path.stat().st_size > MAX_BACKGROUND_BYTES:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            kind = image_kind(data)
            if kind:
                return data, kind[1]
        return None

    def set_background(self, data: bytes) -> None:
        kind = image_kind(data)
        if kind is None:
            raise UserError("mande uma imagem PNG, JPEG ou WebP")
        folder = self.ctx.paths.config_dir
        with self._acting:
            folder.mkdir(parents=True, exist_ok=True)
            handle, name = tempfile.mkstemp(prefix=".painel-fundo", dir=folder)
            try:
                with os.fdopen(handle, "wb") as file:
                    file.write(data)
                target = folder / f"painel-fundo.{kind[0]}"
                os.replace(name, target)
            except BaseException:
                Path(name).unlink(missing_ok=True)
                raise
            for path in self._backgrounds():
                if path != target:
                    path.unlink(missing_ok=True)

    def clear_background(self) -> None:
        with self._acting:
            for path in self._backgrounds():
                path.unlink(missing_ok=True)

    def commands(self) -> Section:
        """Catálogo para a busca. Só leitura: o painel copia o comando, não roda."""
        _ctx, flags, _error = self._settings()
        return clean(read_commands(flags))

    def _routines(self, ctx: Context) -> Section:
        items = []
        for routine in automation.ROUTINES.values():

            def ask(routine: automation.Routine = routine) -> Section:
                return {"refusal": _refusal(ctx, routine)}

            # Medir a tomada abre processo; o resto (pausa, desligada) é lido na hora.
            slow = routine.budget.require_charging
            found = self._cached(f"routine {routine.name}", ask) if slow else ask()
            items.append(_routine(routine, found["refusal"]))
        return {"items": items}

    def _read(self, read: Callable[[], Section]) -> Section:
        """Uma seção ilegível não derruba as outras, e nunca aparece como vazia."""
        try:
            return {"status": "ok", **read()}
        except KNOWN_ERRORS as exc:
            return {"status": "error", "detail": str(exc)}
        except Exception as exc:  # arquivo mexido à mão, com um campo a menos, por exemplo
            self.ctx.logger.warning("painel: seção ilegível (%s)", type(exc).__name__)
            return {"status": "error", "detail": "dado com formato inesperado"}

    def _server_ctx(self) -> Context:
        ctx, flags, error = self._settings()
        if error:
            raise UserError(error)
        if not flags.get("server", False):
            raise UserError("módulo server desligado em modules.toml")
        return ctx

    def service_states(self) -> list[services.ServiceInfo]:
        """Só o estado de cada serviço, sem medir o resto do aparelho. Para quem olha sempre."""
        unit = server.runit(self._server_ctx())
        return unit.list() if unit.installed else []

    def service_log(self, name: str) -> Section:
        """O mesmo que `ryx server logs`."""
        lines = server.runit(self._server_ctx()).tail(name, SERVICE_LOG_LINES)
        return clean(
            {"exists": lines is not None, "lines": [x[:LOG_LINE_CHARS] for x in lines or []]}
        )

    def service_action(self, name: str, action: str, plan: str | None) -> Section:
        """Como `cancel`: simula, devolve o hash e só faz se o serviço continua como estava.

        Quem decide e quem faz é `server.act`, a função de `ryx server start` e das outras ações.
        """
        ctx = self._server_ctx()
        with self._acting:  # duas abas não mandam ordens cruzadas ao mesmo serviço
            found = server.runit(ctx).info(name)
            # O pid de quem está caindo muda o tempo todo e não quer dizer nada.
            pid = found.pid if found.state == services.RUNNING else None
            target = f"{name} {found.state} {pid} {found.enabled}"
            digest = Plan(f"server.{action}", (name,), target, __version__).digest()
            if plan is not None and plan != digest:
                raise UserError("o serviço mudou depois da simulação: nada foi feito")
            lines: list[str] = []
            apply = plan is not None
            # Confirmar na tela, com o hash do plano, é o `--apply --yes` da CLI.
            server.act(replace(ctx, out=lines.append), name, action, apply=apply, yes=apply)
        warning = server.action_warning(name, action, found.enabled)
        return clean({"applied": apply, "plan": digest, "lines": lines, "warning": warning})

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
