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

from ryx.core.outcome import UserError
from ryx.core.paths import Paths, mesh_files
from ryx.core.state import save_state
from ryx.core.text import printable
from ryx.host import services
from ryx.host.guard import SERVICE as GUARD
from ryx.network import access, guests, mesh_tasks, pairing, panel_app, wire
from ryx.network.errors import MeshError, RefusedError

CARD = "ryx1."
MAX_CARD = 2000
FIELDS = {"id": str, "name": str, "key": str, "host": str, "port": int, "user": str, "hostkey": str}
ACTIONS = ("start", "stop", "restart")
MAX_SERVICES = 60
MAX_AT_ONCE = 6
ANNOUNCE_S = 1800  # quem estava desligado é avisado na próxima meia hora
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


def handlers(paths: Paths, unit: Callable[[], services.Runit]) -> dict[str, wire.Handler]:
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

    def on_leave(peer_id: str, _peer: Mapping[str, Any], _body: object) -> dict[str, Any]:
        """Quem saiu só tira a si mesmo: o id vem da chave que abriu a conexão."""
        mesh_tasks.revoke(paths, paths.home, peer_id)
        return {"left": True}

    def on_moved(peer_id: str, _peer: Mapping[str, Any], body: Mapping[str, Any]) -> dict[str, Any]:
        pairing.move(paths, peer_id, body["host"], body["port"])
        return {"moved": True}

    def on_panel(peer_id: str, peer: Mapping[str, Any], body: Mapping[str, Any]) -> dict[str, Any]:
        """Convite de um minuto para o painel daqui. A porta de lá vai junto: só ela será aceita."""
        if not mesh_tasks.may_run(paths, peer_id, mesh_tasks.PANEL):
            raise MeshError("painel não liberado para este par")
        there = body["port"]
        if type(there) is not int or not guests.LOW_PORT <= there <= guests.HIGH_PORT:
            raise MeshError("porta inválida")
        port = panel_app.key(paths)[0]
        if there == port:  # seria confundida com a sessão do próprio celular
            raise MeshError("escolha outra porta")
        if peer.get("panel_port") != port:
            raise MeshError("a porta do painel mudou; tire e dê de novo a permissão")
        return {"port": port, "token": guests.issue(paths, peer_id, there)}

    return {
        "panel": on_panel,
        "services": on_services,
        "service": on_service,
        "leave": on_leave,
        "moved": on_moved,
    }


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
        for key, peer in sorted(pairing.load_peers(paths).items())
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


# ---- endereço que muda ---------------------------------------------------------------------------


def announce(
    paths: Paths,
    host: str | None,
    port: int,
    now: float,
    caller: Callable[..., dict[str, Any]] = mesh_tasks.contact,
) -> int:
    """O Wi-Fi trocou o endereço daqui: conta a cada par, pela chave de sempre. Devolve quantos."""
    peers = {
        peer_id: peer
        for peer_id, peer in pairing.load_peers(paths).items()
        if peer["state"] == "AUTHORIZED" and "endpoint" in peer and access.receives(peer)
    }
    if not pairing.nearby(host) or not peers:
        return 0
    file = mesh_files(paths).root / "address.json"
    try:
        old = json.loads(file.read_text(encoding="utf-8"))
        same = old["host"] == host and old["port"] == port
        told, wait = [str(item) for item in old["told"]], float(old["next"])
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        same, told, wait = False, [], 0.0
    if not same:
        told, wait = [], 0.0
    missing = [peer_id for peer_id in peers if peer_id not in told]
    if not missing or (now < wait <= now + ANNOUNCE_S):
        return 0
    done = []
    for peer_id in missing:
        try:
            caller(paths, peer_id, "moved", body={"host": host, "port": port})
        except RefusedError:
            pass  # respondeu, mas é de uma versão que não conhece o aviso
        except (MeshError, OSError):
            continue
        done.append(peer_id)
    known = [peer_id for peer_id in told if peer_id in peers]
    save_state(file, {"host": host, "port": port, "told": known + done, "next": now + ANNOUNCE_S})
    return len(done)
