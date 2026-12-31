"""Parear, revogar e mudar o endereço de um par (ADR-0004).

A pessoa confere a impressão digital nos dois aparelhos; o par só entra se a digitada bater com a da
chave recebida (M1). Revogar tira a linha e marca o par como REVOKED: o RPC o recusa mesmo se a
linha voltar à mão (M2).
"""

from __future__ import annotations

import ipaddress
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ryx.core.paths import Paths, mesh_files
from ryx.network import access
from ryx.network.errors import AlreadyRevoked, MeshError, StoreError
from ryx.network.identity import NODE_ID_RE, PublicKey, load_identity, parse_public_key
from ryx.network.meshstore import MESH_VERSION, Clock, locked, read_json, save_peers

VPN = ipaddress.ip_network("100.64.0.0/10")  # o endereço que as VPNs entre aparelhos usam
TRUST_STATES = ("AUTHORIZED", "REVOKED")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int
    user: str
    host_key: PublicKey


def make_endpoint(host: str, port: int, user: str, host_key: str) -> Endpoint:
    if not HOST_RE.fullmatch(host):
        raise MeshError(f"host inválido: {host!r}")
    if not 1 <= port <= 65535:
        raise MeshError(f"porta inválida: {port}")
    if not USER_RE.fullmatch(user):
        raise MeshError(f"usuário inválido: {user!r}")
    return Endpoint(host, port, user, parse_public_key(host_key))


def nearby(host: object) -> bool:
    """IPv4 da rede da casa ou da VPN. Nome, internet e o próprio aparelho não valem."""
    try:
        found = ipaddress.IPv4Address(host if isinstance(host, str) else "")
    except ValueError:
        return False
    odd = found.is_loopback or found.is_unspecified or found.is_multicast or found.is_reserved
    return (found.is_private or found in VPN) and not odd


def _check_peer(peer_id: str, peer: Any) -> None:
    """Levanta MeshError se faltar ou estiver estragado um campo que o resto do mesh usa."""
    ok = (
        NODE_ID_RE.fullmatch(peer_id)
        and isinstance(peer, dict)
        and peer.get("state") in TRUST_STATES
        and all(isinstance(peer.get(field), str) for field in ("key", "name", "fingerprint"))
    )
    if not ok:
        raise MeshError("campo ausente ou com formato inválido")
    parse_public_key(peer["key"])
    revoked = peer.get("revoked_keys", [])
    if not isinstance(revoked, list) or not all(isinstance(line, str) for line in revoked):
        raise MeshError("revoked_keys com formato inválido")
    if not isinstance(peer.get("calls_only", False), bool):
        raise MeshError("calls_only com formato inválido")
    port = peer.get("panel_port", 1024)
    if type(port) is not int or not 1024 <= port <= 65535:
        raise MeshError("panel_port com formato inválido")
    if "via" in peer and not (isinstance(peer["via"], str) and NODE_ID_RE.fullmatch(peer["via"])):
        raise MeshError("via com formato inválido")
    if "endpoint" not in peer:
        return
    where = peer["endpoint"]
    texts = isinstance(where, dict) and all(
        isinstance(where.get(field), str) for field in ("host", "user", "host_key")
    )
    if not texts or not isinstance(where.get("port"), int):
        raise MeshError("endereço com formato inválido")
    make_endpoint(where["host"], where["port"], where["user"], where["host_key"])


def load_peers(paths: Paths) -> dict[str, dict[str, Any]]:
    files = mesh_files(paths)
    data = read_json(files.peers, "lista de pares")
    if data is None:
        return {}
    if not isinstance(data, dict) or data.get("version") != MESH_VERSION:
        raise StoreError(files.peers, "lista de pares", "formato ou versão desconhecidos")
    peers = data.get("peers")
    if not isinstance(peers, dict):
        raise StoreError(files.peers, "lista de pares", "'peers' precisa ser um objeto")
    for peer_id, peer in peers.items():
        try:
            _check_peer(peer_id, peer)
        except MeshError as exc:
            detail = f"par {peer_id!r} inválido: {exc}"
            raise StoreError(files.peers, "lista de pares", detail) from exc
    return peers


def _now_iso(now: Clock) -> str:
    return datetime.fromtimestamp(now(), UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class PairPlan:
    peer_id: str
    name: str
    key: PublicKey
    endpoint: Endpoint | None
    replaces: str | None  # estado anterior do mesmo par, se houver
    revoked_key: str | None = None  # id do par revogado que já usou esta chave


def plan_pair(
    paths: Paths,
    peer_id: str,
    name: str,
    key_text: str,
    fingerprint: str,
    endpoint: Endpoint | None = None,
) -> PairPlan:
    """Valida tudo antes de gravar. A impressão digital digitada bate com a da chave (M1)."""
    if not NODE_ID_RE.fullmatch(peer_id):
        raise MeshError(f"id de nó inválido: {peer_id!r} (16 caracteres hexadecimais)")
    if not NAME_RE.fullmatch(name):
        raise MeshError(f"nome inválido: {name!r} (minúsculas, números e '-')")
    key = parse_public_key(key_text)
    if fingerprint.strip() != key.fingerprint:
        raise MeshError(
            f"impressão digital não confere: digitada {fingerprint.strip()!r}, "
            f"a chave recebida tem {key.fingerprint}. Não pareie."
        )
    own = load_identity(paths)
    if own is None:
        raise MeshError("este nó ainda não tem identidade: rode ryx node init --apply")
    if peer_id == own.node_id or key.blob == own.key.blob:
        raise MeshError("um nó não pode parear consigo mesmo")
    peers = load_peers(paths)
    _refuse_shared(peers, peer_id, key)
    _refuse_loose(paths.home, key)
    previous = peers.get(peer_id, {}).get("state")
    return PairPlan(peer_id, name, key, endpoint, previous, _revoked_with(peers, key))


def _refuse_shared(peers: Mapping[str, Mapping[str, Any]], peer_id: str, key: PublicKey) -> None:
    """Chave em dois pares: revogar um deixaria o outro valendo."""
    for other_id, other in peers.items():
        if other_id != peer_id and other["key"] == key.line and other["state"] == "AUTHORIZED":
            raise MeshError(f"essa chave já pertence ao par {other_id} ({other['name']})")


def _revoked_with(peers: Mapping[str, Mapping[str, Any]], key: PublicKey) -> str | None:
    """Quem escolhe o node_id é o próprio par: o que identifica um revogado é a chave."""
    for peer_id in sorted(peers):
        peer = peers[peer_id]
        if key.line in peer.get("revoked_keys", []):
            return peer_id
        if peer["state"] == "REVOKED" and peer["key"] == key.line:
            return peer_id
    return None


def _refuse_loose(home: Path, key: PublicKey) -> None:
    where = access.loose_keys(home, key)
    if where:
        raise MeshError(
            f"essa chave já está fora do bloco do ryx ({'; '.join(where)}) e lá dá shell livre. "
            "Tire a linha à mão e pareie de novo."
        )


def apply_pair(
    paths: Paths,
    home: Path,
    plan: PairPlan,
    command: str | None,
    now: Clock = time.time,
    accept_revoked: bool = False,
    calls_only: bool = False,
    via: str | None = None,
) -> Path | None:
    """Grava o par e reescreve o bloco. Devolve a cópia do authorized_keys anterior, se houve.

    Com `calls_only`, só este nó chama: o par não ganha linha no authorized_keys e o RPC o recusa.

    Chave de par revogado só volta com `accept_revoked`, que é uma confirmação à parte. `via` é o
    par que trouxe este: revogar aquele leva este junto.
    """
    files = mesh_files(paths)
    with locked(files):
        peers = load_peers(paths)
        _refuse_shared(peers, plan.peer_id, plan.key)  # outro processo pode ter pareado agora
        revoked = _revoked_with(peers, plan.key)
        if revoked is not None and not accept_revoked:
            raise MeshError(
                f"essa chave é do par revogado {revoked}. Se quer mesmo devolver o acesso, "
                "acrescente --accept-revoked-key"
            )
        _refuse_loose(home, plan.key)
        record: dict[str, Any] = {
            "name": plan.name,
            "key": plan.key.line,
            "fingerprint": plan.key.fingerprint,
            "state": "AUTHORIZED",
            "paired_at": _now_iso(now),
        }
        if plan.endpoint is not None:
            record["endpoint"] = {
                "host": plan.endpoint.host,
                "port": plan.endpoint.port,
                "user": plan.endpoint.user,
                "host_key": plan.endpoint.host_key.line,
            }
        if calls_only:
            if plan.endpoint is None:
                raise MeshError("par só para chamar precisa de endereço: --host, --user e a chave")
            record["calls_only"] = True
        if via is not None:
            record["via"] = via
        # Id revogado que volta com chave nova: a chave velha continua lembrada como revogada.
        before = peers.get(plan.peer_id, {})
        revoked_keys = [*before.get("revoked_keys", [])]
        if before.get("state") == "REVOKED":
            revoked_keys.append(before["key"])
        revoked_keys = [line for line in dict.fromkeys(revoked_keys) if line != plan.key.line]
        if revoked_keys:
            record["revoked_keys"] = revoked_keys
        peers[plan.peer_id] = record
        return access.sync(paths, home, peers, command, peers_first=False)


def _cut(peer: dict[str, Any], now: Clock) -> None:
    peer["state"] = "REVOKED"
    peer["revoked_at"] = _now_iso(now)
    for field in ("endpoint", "grants", "panel_port"):
        peer.pop(field, None)


def revoke(
    paths: Paths, home: Path, peer_id: str, command: str | None = None, now: Clock = time.time
) -> Path | None:
    """Corta o acesso primeiro: ambiente ou arquivo ruim não pode impedir a revogação."""
    files = mesh_files(paths)
    with locked(files):
        peers = load_peers(paths)
        peer = peers.get(peer_id)
        if peer is None:
            raise MeshError(f"par desconhecido: {peer_id}")
        repeated = peer["state"] == "REVOKED"
        if not repeated:
            _cut(peer, now)
        for other in peers.values():  # quem ele trouxe sai com ele
            if other.get("via") == peer_id and other["state"] == "AUTHORIZED":
                _cut(other, now)
        # Revogação cortada no meio deixa a linha do par: repetir o comando termina o serviço.
        try:
            backup = access.sync(paths, home, peers, command, peers_first=True)
        except MeshError as exc:
            raise MeshError(
                f"o par {peer_id} já é recusado neste nó, mas a linha dele pode ter ficado no "
                f"authorized_keys: {exc}. Corrija e repita o comando"
            ) from exc
        if repeated and backup is None:
            raise AlreadyRevoked(f"par já revogado: {peer_id}")
        return backup


def reach_panel(
    paths: Paths, home: Path, peer_id: str, port: int | None, command: str | None = None
) -> None:
    """Abre ou fecha, na linha deste par, o caminho até a porta do painel."""
    with locked(mesh_files(paths)):
        peers = load_peers(paths)
        peer = peers.get(peer_id)
        if port is not None and (peer is None or not access.receives(peer)):
            raise MeshError(f"par não autorizado: {peer_id}")
        if peer is None or peer.get("panel_port") == port:
            return
        if port is None:
            del peer["panel_port"]
        else:
            peer["panel_port"] = port
        _check_peer(peer_id, peer)
        access.sync(paths, home, peers, command, peers_first=port is None)


def move(paths: Paths, peer_id: str, host: object, port: object) -> None:
    """O próprio par diz onde está agora. A chave do sshd dele continua a fixada no pareamento."""
    if not nearby(host) or type(port) is not int:
        raise MeshError("endereço novo não aceito: precisa ser da sua rede")
    files = mesh_files(paths)
    with locked(files):
        peers = load_peers(paths)
        peer = peers.get(peer_id, {})
        where = peer.get("endpoint")
        if peer.get("state") != "AUTHORIZED" or not isinstance(where, dict):
            raise MeshError("este par não tem endereço para trocar")
        make_endpoint(str(host), port, where["user"], where["host_key"])
        if (where["host"], where["port"]) != (host, port):
            where["host"], where["port"] = host, port
            save_peers(paths, peers)
