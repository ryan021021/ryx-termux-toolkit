"""Vários celulares como um servidor só (ADR-0027): cartão, visão e serviços dos outros.

O mesh continua sem shell. Um par liberado com `servicos` vê os serviços daqui e liga, para ou
religa só os que o ryx criou; cadastrar, apagar ou trocar o comando continua sendo só aqui.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ryx import mesh, mesh_tasks, services
from ryx.guard import SERVICE as GUARD
from ryx.mesh import MeshError
from ryx.modules import UserError
from ryx.paths import Paths
from ryx.text import printable

CARD = "ryx1."
MAX_CARD = 2000
FIELDS = {"id": str, "name": str, "key": str, "host": str, "port": int, "user": str, "hostkey": str}
ACTIONS = ("start", "stop", "restart")
MAX_SERVICES = 60
MAX_AT_ONCE = 6
STATES = (services.RUNNING, services.STOPPED, services.FAILING, services.UNKNOWN)

# ---- cartão: tudo o que o outro aparelho precisa, numa linha ------------------------------------


def make_card(fields: Mapping[str, Any]) -> str:
    raw = json.dumps(dict(fields), separators=(",", ":"), sort_keys=True).encode()
    return CARD + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def check_code(card: str) -> str:
    """16 letras tiradas do cartão inteiro: trocar a chave ou o endereço no caminho muda todas."""
    digest = base64.b32encode(hashlib.sha256(card.encode()).digest()).decode().lower()
    return "-".join(digest[i : i + 4] for i in range(0, 16, 4))


def read_card(card: str) -> dict[str, Any]:
    text = "".join(card.split())  # o mensageiro pode quebrar a linha
    if not text.startswith(CARD) or len(text) > MAX_CARD:
        raise MeshError("isso não é um cartão; no outro aparelho rode: ryx node card")
    body = text[len(CARD) :]
    try:
        raw = base64.b64decode(body + "=" * (-len(body) % 4), altchars=b"-_", validate=True)
        found = json.loads(raw.decode("utf-8"))
    except (binascii.Error, ValueError, RecursionError) as exc:
        raise MeshError("cartão incompleto ou estragado; copie de novo") from exc
    if not isinstance(found, dict) or set(found) != set(FIELDS):
        raise MeshError("cartão de outra versão do ryx; atualize os dois aparelhos")
    if any(type(found[name]) is not kind for name, kind in FIELDS.items()):
        raise MeshError("cartão com campo inválido")
    return {**found, "card": text}


def same_code(card: str, typed: str) -> bool:
    clean = "".join(char for char in typed.lower() if char.isalnum())
    return clean == check_code(card).replace("-", "")


# ---- lado que recebe -----------------------------------------------------------------------------


def handlers(paths: Paths, unit: Callable[[], services.Runit]) -> dict[str, mesh.Handler]:
    def check(peer_id: str) -> services.Runit:
        if not mesh_tasks.may_run(paths, peer_id, mesh_tasks.SERVICES):
            raise MeshError("serviços não liberados para este par")
        found = unit()
        if not found.installed:
            raise MeshError("este nó não tem serviços")
        return found

    def on_services(peer_id: str, _peer: Mapping[str, Any], _body: object) -> dict[str, Any]:
        found = check(peer_id)
        return {
            "services": [
                {
                    "name": item.name,
                    "state": item.state,
                    "enabled": item.enabled,
                    "mine": item.managed and item.name != GUARD,
                }
                for item in found.list()[:MAX_SERVICES]
            ]
        }

    def on_service(peer_id: str, _peer: Mapping[str, Any], body: Mapping[str, Any]) -> Any:
        found, name, action = check(peer_id), body["name"], body["action"]
        if not isinstance(name, str) or action not in ACTIONS:
            raise MeshError("pedido de serviço inválido")
        # sshd, a guarda e o que a pessoa criou à mão ficam fora: pararia o próprio servidor.
        if name not in found.names() or not found.managed(name) or name == GUARD:
            raise MeshError("esse serviço não pode ser comandado de fora")
        try:
            state = found.act(name, action).state
        except UserError as exc:
            raise MeshError(printable(str(exc), 200)) from exc
        return {"name": name, "state": state}

    return {"services": on_services, "service": on_service}


# ---- lado que chama ------------------------------------------------------------------------------


def _facts(raw: object) -> dict[str, Any]:
    """Só número e sim ou não: o que o outro aparelho diz é texto de fora."""
    if not isinstance(raw, dict):
        return {}
    items = list(raw.items())[:40]
    return {
        printable(str(key), 40): value
        for key, value in items
        if value is None or isinstance(value, (bool, int, float))
    }


def _services(raw: object) -> list[dict[str, Any]]:
    rows = raw.get("services") if isinstance(raw, dict) else None
    found = []
    for row in rows[:MAX_SERVICES] if isinstance(rows, list) else []:
        if isinstance(row, dict) and isinstance(row.get("name"), str):
            state = row.get("state")
            found.append(
                {
                    "name": printable(row["name"], 60),
                    "state": state if state in STATES else services.UNKNOWN,
                    "enabled": row.get("enabled") is True,
                    "mine": row.get("mine") is True,
                }
            )
    return found


def _one(paths: Paths, peer_id: str, peer: Mapping[str, Any], call: mesh_tasks.Caller) -> Any:
    found: dict[str, Any] = {
        "id": peer_id, "name": peer["name"], "online": False, "version": None,
        "facts": {}, "services": None, "detail": None,
    }  # fmt: skip
    try:
        reply = call(paths, peer_id, "capabilities")
        found["online"] = True
        result = reply.get("result")
        if not reply.get("ok") or not isinstance(result, dict):
            found["detail"] = f"recusou: {printable(str(reply.get('error')), 200)}"
            return found
        found["version"] = printable(str(result.get("version")), 40)
        found["facts"] = _facts(result.get("facts"))
        reply = call(paths, peer_id, "services")
        if reply.get("ok"):
            found["services"] = _services(reply.get("result"))
        else:
            found["detail"] = printable(str(reply.get("error")), 200)
    except MeshError as exc:
        found["detail"] = printable(str(exc), 200)
    return found


def look(paths: Paths, call: mesh_tasks.Caller = mesh_tasks.contact) -> list[dict[str, Any]]:
    """Pergunta a todos ao mesmo tempo. Quem não responde aparece fora do ar, sem medida."""
    peers = {
        key: peer
        for key, peer in sorted(mesh.load_peers(paths).items())
        if peer["state"] == "AUTHORIZED" and "endpoint" in peer
    }
    if not peers:
        return []
    with ThreadPoolExecutor(max_workers=min(MAX_AT_ONCE, len(peers))) as pool:
        return list(pool.map(lambda key: _one(paths, key, peers[key], call), peers))


def order(
    paths: Paths, peer_id: str, name: str, action: str,
    call: mesh_tasks.Caller = mesh_tasks.contact,
) -> str:  # fmt: skip
    reply = call(paths, peer_id, "service", {"name": name, "action": action})
    if not reply.get("ok"):
        raise MeshError(f"o outro aparelho recusou: {printable(str(reply.get('error')), 200)}")
    result = reply.get("result")
    state = result.get("state") if isinstance(result, dict) else None
    if state not in STATES:
        raise MeshError(
            "o outro aparelho respondeu algo que não entendi; confira com: ryx node fleet"
        )
    return state
