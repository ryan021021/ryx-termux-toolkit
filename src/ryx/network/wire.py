"""A mensagem entre aparelhos e quem a atende.

Uma mensagem JSON por conexão, tamanho máximo, esquema fechado, janela de tempo e nonce de uso único
por par (M3, M5). `ping` e `status` respondem aqui; os outros tipos vêm de `mesh_tasks.handlers`.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import select
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager, suppress
from typing import IO, Any

from ryx.core.locks import KERNEL_LOCK, LockBusy, exclusive
from ryx.core.paths import MeshFiles, Paths, mesh_files
from ryx.core.state import save_state
from ryx.core.text import printable
from ryx.network import access, pairing
from ryx.network.errors import MeshBusy, MeshError, StoreError
from ryx.network.identity import load_identity, parse_public_key
from ryx.network.meshstore import MESH_VERSION, Clock, locked, read_json

MAX_MESSAGE_BYTES = 64 * 1024
CLOCK_SKEW_S = 120
MAX_TS = 2**53  # acima disso a conta com o relógio (float) estoura
NONCE_TTL_S = 2 * CLOCK_SKEW_S
# Tipo → campos obrigatórios de `body`. Tupla vazia: a mensagem não leva `body`.
MESSAGE_BODY: dict[str, tuple[str, ...]] = {
    "ping": (),
    "status": (),
    "capabilities": (),
    "services": (),
    "service": ("name", "action"),
    "submit": ("key", "kind", "args"),
    "take": ("models", "facts", "wait"),
    "done": ("key", "ok", "text", "model"),
    "leave": (),
    "moved": ("host", "port"),
    "panel": ("port",),
    "others": (),
    "introduce": ("card",),
}
MESSAGE_TYPES = tuple(MESSAGE_BODY)
# Não levam campos, mas escrevem: um tira quem mandou do registro, o outro apresenta quem mandou.
WRITING = ("leave", "others")
READ_TYPES = tuple(kind for kind, body in MESSAGE_BODY.items() if not body and kind not in WRITING)
READ_TIMEOUT_S = 10  # para a mensagem do par chegar inteira
MAX_RPC_PER_PEER = 4
NONCE_RE = re.compile(r"^[0-9a-f]{32}$")
Handler = Callable[[str, Mapping[str, Any], Mapping[str, Any]], dict[str, Any]]


def _reply(nonce: object, ok: bool, body: Any, retry: bool = False) -> dict[str, Any]:
    reply: dict[str, Any] = {"v": MESH_VERSION, "id": nonce if isinstance(nonce, str) else None}
    reply["ok"] = ok
    reply["result" if ok else "error"] = body
    if retry:
        reply["retry"] = True
    return reply


def _validate_message(raw: bytes, now: float) -> dict[str, Any]:
    if len(raw) > MAX_MESSAGE_BYTES:
        raise MeshError(f"mensagem grande demais (máximo {MAX_MESSAGE_BYTES} bytes)")
    try:
        message = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise MeshError("mensagem não é JSON válido") from exc
    if not isinstance(message, dict) or set(message) - {"body"} != {"v", "id", "ts", "type"}:
        raise MeshError("mensagem precisa ter exatamente: v, id, ts, type (e body, se o tipo usa)")
    if message["v"] != MESH_VERSION or isinstance(message["v"], bool):
        raise MeshError(f"versão de protocolo não suportada: {printable(repr(message['v']))}")
    if not isinstance(message["id"], str) or not NONCE_RE.fullmatch(message["id"]):
        raise MeshError("id da mensagem inválido (32 caracteres hexadecimais)")
    ts = message["ts"]
    if isinstance(ts, bool) or not isinstance(ts, int):
        raise MeshError("ts precisa ser inteiro (segundos desde 1970)")
    if not 0 <= ts < MAX_TS or abs(now - ts) > CLOCK_SKEW_S:
        raise MeshError(f"mensagem fora da janela de tempo (±{CLOCK_SKEW_S}s)")
    kind = message["type"]
    if not isinstance(kind, str) or kind not in MESSAGE_BODY:
        raise MeshError(f"tipo de mensagem não permitido: {printable(repr(kind))}")
    fields = MESSAGE_BODY[kind]
    if not fields:
        if "body" in message:
            raise MeshError(f"mensagem {kind} não leva body")
        return message
    body = message.get("body")
    if not isinstance(body, dict) or set(body) != set(fields):
        raise MeshError(f"body de {kind} precisa ter exatamente: {', '.join(fields)}")
    return message


def _consume_nonce(files: MeshFiles, peer_id: str, nonce: str, now: float) -> None:
    what = "registro de nonces"
    data = read_json(files.nonces, what)
    seen: dict[str, dict[str, int]] = {} if data is None else data
    # Estragado, recusa: começar um vazio aceitaria de novo as mensagens dos últimos minutos.
    if not isinstance(seen, dict) or not all(
        isinstance(v, dict) and all(isinstance(ts, int) for ts in v.values()) for v in seen.values()
    ):
        raise StoreError(files.nonces, what, "formato desconhecido")
    mine = {n: ts for n, ts in seen.get(peer_id, {}).items() if ts >= now - NONCE_TTL_S}
    if nonce in mine:
        raise MeshError("mensagem repetida (replay): id já usado")
    mine[nonce] = int(now)
    seen[peer_id] = mine
    save_state(files.nonces, seen)


@contextmanager
def rpc_slot(paths: Paths, peer_id: str) -> Iterator[None]:
    """Uma das vagas do par. São travas do kernel: processo morto solta a dele."""
    peer = pairing.load_peers(paths).get(peer_id)
    if peer is None or peer["state"] != "AUTHORIZED":
        raise MeshError("par não autorizado")
    if not KERNEL_LOCK:  # sem flock, a vaga de um processo morto ficaria presa
        yield
        return
    root = mesh_files(paths).root
    with ExitStack() as held:
        for number in range(MAX_RPC_PER_PEER):
            with suppress(LockBusy):
                held.enter_context(exclusive(root / f"rpc-{peer_id}-{number}.lock"))
                break
        else:
            raise MeshBusy(f"par com {MAX_RPC_PER_PEER} conexões abertas neste nó")
        yield


def read_message(stream: IO[bytes], timeout: float = READ_TIMEOUT_S) -> bytes:
    """Lê até o fim, até o tamanho máximo ou até o prazo, que vale para a mensagem inteira."""
    if os.name != "posix":  # no Windows o select não aceita pipe
        return stream.read(MAX_MESSAGE_BYTES + 1)
    fd, data, deadline = stream.fileno(), b"", time.monotonic() + timeout
    while len(data) <= MAX_MESSAGE_BYTES:
        ready, _, _ = select.select([fd], [], [], max(0.0, deadline - time.monotonic()))
        if not ready:
            raise MeshError(f"a mensagem não chegou inteira em {timeout:.0f} s")
        chunk = os.read(fd, MAX_MESSAGE_BYTES + 1 - len(data))
        if not chunk:
            break
        data += chunk
    return data


def refusal(exc: BaseException, nonce: object = None) -> dict[str, Any]:
    """Resposta de recusa. O par só vê o motivo quando ele foi escrito para isso."""
    if isinstance(exc, StoreError):  # o par não vê o caminho; pode repetir depois do conserto
        return _reply(nonce, False, f"{exc.what} ilegível neste nó", retry=True)
    if isinstance(exc, MeshError):
        return _reply(nonce, False, str(exc), retry=isinstance(exc, MeshBusy))
    if isinstance(exc, OSError):  # disco cheio, sem permissão
        why = exc.strerror or "desconhecido"
        return _reply(nonce, False, f"erro de disco neste nó: {why}", retry=True)
    return _reply(nonce, False, "erro interno neste nó", retry=True)


def handle_rpc(
    paths: Paths,
    peer_id: str,
    raw: bytes,
    version: str,
    now: Clock = time.time,
    handlers: Mapping[str, Handler] | None = None,
    key: str | None = None,
    on_error: Callable[[Exception], None] | None = None,
) -> dict[str, Any]:
    """Processa uma mensagem de um par. Nunca levanta exceção: erro vira resposta com ok=false.

    `key` é a impressão digital da chave que abriu a conexão, dita pelo comando forçado; `None` é só
    para quem chama dentro do próprio processo. `on_error` recebe a exceção, para o log local.
    """
    files = mesh_files(paths)
    nonce: object = None
    try:
        identity = load_identity(paths)
        if identity is None:
            raise MeshError("este nó não tem identidade")
        peer = pairing.load_peers(paths).get(peer_id)
        if peer is None or not access.receives(peer):
            raise MeshError("par não autorizado")
        if key is not None and key != parse_public_key(peer["key"]).fingerprint:
            raise MeshError(
                "a chave desta conexão não é a do registro: no nó que recebe, pareie de novo"
            )
        current = now()
        message = _validate_message(raw, current)
        nonce = message["id"]
        with locked(files):
            _consume_nonce(files, peer_id, message["id"], current)
        if message["type"] == "ping":
            return _reply(nonce, True, {"pong": True})
        if message["type"] == "status":
            return _reply(nonce, True, {"node_id": identity.node_id, "version": version})
        handler = (handlers or {}).get(message["type"])
        if handler is None:
            raise MeshError(f"este nó não atende mensagens {message['type']}")
        return _reply(nonce, True, handler(peer_id, peer, message.get("body", {})))
    except Exception as exc:
        if on_error is not None:
            on_error(exc)
        return refusal(exc, nonce)


def new_message(
    kind: str, now: Clock = time.time, body: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    if kind not in MESSAGE_TYPES:
        raise MeshError(f"tipo de mensagem não permitido: {kind!r}")
    message = {"v": MESH_VERSION, "id": secrets.token_hex(16), "ts": int(now()), "type": kind}
    return message if body is None else {**message, "body": dict(body)}
