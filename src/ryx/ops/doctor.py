"""O diagnóstico do ambiente e do nó. Nunca altera nada."""

from __future__ import annotations

import shutil
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from ryx.core import capabilities
from ryx.core.capabilities import read_mem_available_mb, read_mem_total_mb
from ryx.core.outcome import FAIL, OK, WARN, Check
from ryx.core.registry import Context
from ryx.core.state import StateError, load_state
from ryx.host import sshd
from ryx.network import access, pairing
from ryx.network.errors import MeshError
from ryx.network.identity import parse_public_key
from ryx.work.scheduler import LOW_MEMORY_MB

# Severidades (§22)
SEV_INFO = "INFO"
SEV_NOTICE = "NOTICE"
SEV_WARNING = "WARNING"
SEV_ERROR = "ERROR"
SEV_CRITICAL = "CRITICAL"
SEVERITIES = (SEV_INFO, SEV_NOTICE, SEV_WARNING, SEV_ERROR, SEV_CRITICAL)
# Estados de Nó (§22)
NODE_HEALTHY = "HEALTHY"
NODE_DEGRADED = "DEGRADED"
NODE_OFFLINE = "OFFLINE"
NODE_BLOCKED = "BLOCKED"
NODE_UNKNOWN = "UNKNOWN"
NODE_STATES = (NODE_HEALTHY, NODE_DEGRADED, NODE_OFFLINE, NODE_BLOCKED, NODE_UNKNOWN)
MIN_PYTHON = capabilities.MIN_PYTHON
DISK_FAIL_MB = 100
DISK_WARN_MB = 500
MEM_WARN_MB = 200
PHANTOM_KILLER_SDK = 31  # Android 12
SHARED_STORAGE = ("/sdcard", "/storage/", "/data/media/", "/mnt/")
COMMANDS = {"git": "pkg install git", "ssh": "pkg install openssh", "curl": "pkg install curl"}


def _existing_ancestor(path: Path) -> Path:
    current = path
    while not current.exists() and current != current.parent:
        current = current.parent
    return current


def mesh_checks(
    ctx: Context, sshd_settings: Callable[[], dict[str, str] | None] | None = None
) -> list[Check]:
    """Com par autorizado, o sshd é porta de entrada do ryx: confere a config dele (M8).

    Sem par, não diz nada: quem não usa o mesh não precisa de sshd.
    """
    try:
        peers = pairing.load_peers(ctx.paths)
    except MeshError as exc:
        return [Check("mesh", FAIL, str(exc), "mova o arquivo e pareie de novo")]
    loose = _loose_checks(ctx, peers)
    count = sum(peer["state"] == "AUTHORIZED" for peer in peers.values())
    if not count:
        return loose
    prefix = Path(ctx.platform.prefix) if ctx.platform.prefix else None
    settings = sshd_settings() if sshd_settings else sshd.read_sshd_settings(prefix)
    found = [Check("mesh", OK, f"{count} par(es) autorizado(s)")]
    return found + loose + sshd.sshd_config_checks(settings, ctx.paths.home)


def _loose_checks(ctx: Context, peers: dict[str, dict]) -> list[Check]:
    """Chave de par, mesmo revogado, fora do bloco do ryx: ali ela dá shell livre."""
    found = []
    for peer_id in sorted(peers):
        try:
            where = access.loose_keys(ctx.paths.home, parse_public_key(peers[peer_id]["key"]))
        except (OSError, MeshError):
            detail = "NÃO VERIFICADO: não consegui conferir o authorized_keys"
            found.append(Check(f"mesh chave {peer_id}", WARN, detail, "confira o arquivo à mão"))
            continue
        if where:
            state = "revogado" if peers[peer_id]["state"] == "REVOKED" else "autorizado"
            detail = f"par {state} com shell livre pela chave fora do bloco: {'; '.join(where)}"
            found.append(Check(f"mesh chave {peer_id}", WARN, detail, "tire a linha à mão"))
    return found


def android_checks(ctx: Context, meminfo: Path) -> list[Check]:
    """O que muda no Android e dá para saber sem root. Fora do Termux, não diz nada."""
    if not ctx.platform.is_termux:
        return []
    found = []
    exposed = [
        name
        for name in ("config_dir", "state_dir", "backup_dir")
        if str(getattr(ctx.paths, name).resolve()).startswith(SHARED_STORAGE)
    ]
    if exposed:
        found.append(
            Check(
                "armazenamento",
                FAIL if exposed != ["backup_dir"] else WARN,
                f"{', '.join(exposed)} no armazenamento compartilhado: outros apps podem ler",
                "deixe as pastas do ryx dentro do HOME do Termux",
            )
        )
    sdk = ctx.platform.android_sdk
    if sdk is None:
        found.append(Check("processos", WARN, "versão do Android não medida (getprop)"))
    elif sdk >= PHANTOM_KILLER_SDK:
        # Não é defeito do aparelho nem algo que o ryx deva desligar: só avisa.
        detail = "o Android 12+ pode encerrar o Termux (sinal 9); tarefa cortada volta à fila"
        found.append(Check("processos", OK, detail))
    total = read_mem_total_mb(meminfo)
    if total is not None and total <= LOW_MEMORY_MB:
        detail = f"{total} MB no total: pouca memória, uma tarefa por vez e nada pesado"
        found.append(Check("memória total", OK, detail))
    return found


def run_checks(
    ctx: Context,
    which: Callable[[str], str | None] = shutil.which,
    disk_usage: Callable[[Path], object] = shutil.disk_usage,
    meminfo: Path = Path("/proc/meminfo"),
    version_info: tuple[int, int] | None = None,
    sshd_settings: Callable[[], dict[str, str] | None] | None = None,
) -> list[Check]:
    checks: list[Check] = []
    py = version_info or sys.version_info[:2]
    ok_py = tuple(py) >= MIN_PYTHON
    checks.append(
        Check(
            "python",
            OK if ok_py else FAIL,
            f"{py[0]}.{py[1]}",
            ""
            if ok_py
            else f"instale Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ (pkg install python)",
        )
    )
    info = ctx.platform
    if info.is_termux:
        checks.append(Check("ambiente", OK, f"Termux (Android {info.android_release or '?'})"))
    else:
        checks.append(
            Check(
                "ambiente",
                WARN,
                f"{info.system}, fora do Termux",
                "alguns módulos só rodam no Termux",
            )
        )
    for command, fix in COMMANDS.items():
        found = which(command)
        checks.append(
            Check(f"comando {command}", OK if found else WARN, found or "não encontrado", fix)
        )
    anchor = _existing_ancestor(ctx.paths.data_dir)
    try:
        free_mb = int(disk_usage(anchor).free // (1024 * 1024))
    except OSError as exc:
        checks.append(Check("disco", WARN, f"não consegui medir ({exc.strerror})"))
    else:
        status = FAIL if free_mb < DISK_FAIL_MB else WARN if free_mb < DISK_WARN_MB else OK
        checks.append(
            Check("disco", status, f"{free_mb} MB livres", "libere espaço (ex.: pkg clean)")
        )
    mem = read_mem_available_mb(meminfo)
    if mem is None:
        checks.append(Check("memória", WARN, "MemAvailable indisponível neste sistema"))
    else:
        checks.append(
            Check(
                "memória",
                WARN if mem < MEM_WARN_MB else OK,
                f"{mem} MB disponíveis",
                "feche apps pesados",
            )
        )
    checks.append(
        Check("config", FAIL, ctx.config_error, "corrija o arquivo indicado")
        if ctx.config_error
        else Check("config", OK, "válida")
    )
    try:
        load_state(ctx.paths.state_file)
        checks.append(Check("estado", OK, "legível"))
    except StateError as exc:
        checks.append(Check("estado", FAIL, str(exc), "mova o state.json e rode de novo"))
    checks.extend(android_checks(ctx, meminfo))
    checks.extend(mesh_checks(ctx, sshd_settings))
    return checks


def determine_node_state(
    checks: list[Check],
    capabilities_list: list[capabilities.Capability] | None = None,
    heartbeat_at: datetime | None = None,
    heartbeat_ttl_s: int = 120,
    offline: bool = False,
    now: datetime | None = None,
) -> tuple[str, str]:
    """Determina (node_state, severity) conforme v2.1 §22.

    Regra estrita: medida vencida (ttl_s) ou heartbeat vencido NUNCA vira HEALTHY; vira UNKNOWN.
    """
    if now is None:
        now = capabilities.utcnow()

    if offline:
        return NODE_OFFLINE, SEV_ERROR

    if heartbeat_at is not None:
        if (now - heartbeat_at).total_seconds() > heartbeat_ttl_s:
            return NODE_UNKNOWN, SEV_WARNING

    caps = capabilities_list or []
    if any(cap.is_stale(now) for cap in caps):
        return NODE_UNKNOWN, SEV_WARNING

    statuses = {c.status for c in checks}
    if FAIL in statuses:
        return NODE_BLOCKED, SEV_CRITICAL

    cap_states = {cap.state for cap in caps}
    if (
        capabilities.UNSUPPORTED in cap_states
        or capabilities.NEEDS_CONFIGURATION in cap_states
        or capabilities.TEMPORARILY_UNAVAILABLE in cap_states
        or WARN in statuses
    ):
        return NODE_DEGRADED, SEV_WARNING if WARN in statuses else SEV_NOTICE

    return NODE_HEALTHY, SEV_INFO
