"""Mesh v1, segunda parte: capacidades, tarefa remota, presença e fila de saída (v2.1 fase 2).

- Permissão: um par só roda tarefa aqui se o dono liberar aquele tipo para aquele par
  (`ryx node grant`). A liberação guarda o hash do plano e passa por `decide_plan` (ADR-0002);
  parear de novo ou revogar apaga as liberações.
- Entrega: pelo menos uma vez. Quem envia escolhe uma chave e repete o mesmo pedido até ter
  resposta; quem recebe devolve o registro que já existe para a chave (M6). Só tipos de leitura.
- Fila de saída: `outbox.json`, limitada e com prazo. Não há processo em segundo plano: quem
  reenvia é `ryx node sync`.
- Presença: a última resposta vista. Medida vencida vira UNKNOWN, nunca ONLINE.
"""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ryx.core import capabilities
from ryx.core.paths import Paths, mesh_files
from ryx.core.permissions import Approval, Level, Plan, decide_plan
from ryx.core.state import StateError, save_state
from ryx.core.text import printable
from ryx.network import access, pairing, ssh
from ryx.network.errors import (
    AlreadyRevoked,
    LinkError,
    MeshBusy,
    MeshError,
    RefusedError,
    SetupError,
    StoreError,
)
from ryx.network.identity import parse_public_key
from ryx.network.meshstore import MESH_VERSION, Clock, locked, read_json, save_peers
from ryx.network.wire import Handler
from ryx.work import scheduler
from ryx.work.facts import measure_facts
from ryx.work.kinds import KINDS, TaskError
from ryx.work.taskqueue import (
    FAILED,
    FINAL_STATES,
    QUEUE_FILE,
    QUEUED,
    RUNNING,
    STATES,
    SUCCEEDED,
    TaskBusy,
    TaskQueue,
)

STORE_VERSION = 1
KEY_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_ARGS_BYTES = 10 * 1024  # cabe o maior texto de validate-config, já em JSON
MAX_RESULT_FIELDS = 16

PRESENCE_TTL_S = 120
ONLINE = "ONLINE"
OFFLINE = "OFFLINE"
UNKNOWN = "UNKNOWN"

PENDING = "PENDING"
CANCELLED = "CANCELLED"
EXPIRED = "EXPIRED"
OUTBOX_STATES = (PENDING, SUCCEEDED, FAILED, EXPIRED, CANCELLED)
OUTBOX_PENDING_LIMIT = 50
OUTBOX_HISTORY = 50
OUTBOX_TTL_S = 24 * 3600
OUTBOX_MAX_ATTEMPTS = 20
PEER_BUDGET_S = 10.0
PRIORITIES = {"low": -1, "normal": 0, "high": 1}

Caller = Callable[..., dict[str, Any]]
Measure = Callable[[int], scheduler.Facts]


# ---------------------------------------------------------------- permissão por par


HELP = "responder"  # o par pega perguntas deste nó e responde com o modelo dele
INTRODUCE = "apresentar"  # o par traz outro aparelho, já com o painel aberto (ADR-0034)
PANEL = "painel"  # o par abre o painel daqui inteiro, por túnel (ADR-0034)
SERVICES = "servicos"  # o par vê os serviços daqui e liga, para ou religa os criados pelo ryx


def remote_kinds() -> list[str]:
    return sorted(name for name, kind in KINDS.items() if kind.read_only)


def grantable() -> list[str]:
    """O que o dono pode liberar a um par: tarefa, pensar por este nó, serviços, ou o painel."""
    return [*remote_kinds(), HELP, SERVICES, PANEL, INTRODUCE]


def _grant_plan(peer_id: str, peer: Mapping[str, Any], kind: str) -> Plan:
    """A liberação vale para este tipo, este par, esta chave e esta versão do protocolo."""
    return Plan("mesh.task", (kind,), f"{peer_id} {peer['key']}", str(MESH_VERSION))


def grant(paths: Paths, peer_id: str, kind: str) -> None:
    if kind not in grantable():
        raise MeshError(f"tipo de tarefa que não pode ser liberado: {kind!r}")
    with locked(mesh_files(paths)):
        peers = pairing.load_peers(paths)
        peer = peers.get(peer_id)
        if peer is None or peer["state"] != "AUTHORIZED":
            raise MeshError(f"par não autorizado: {peer_id}")
        kept = [name for name in grantable() if _allowed(peer_id, peer, name)]
        grants = {name: peer["grants"][name] for name in kept}
        grants[kind] = _grant_plan(peer_id, peer, kind).digest()
        peer["grants"] = grants
        save_peers(paths, peers)


def deny(paths: Paths, peer_id: str, kind: str) -> None:
    with locked(mesh_files(paths)):
        peers = pairing.load_peers(paths)
        peer = peers.get(peer_id)
        repeated = peer is None or not _allowed(peer_id, peer, kind)
        if peer is not None and not repeated:
            del peer["grants"][kind]
            save_peers(paths, peers)
    # Repetir o comando termina a limpeza que a fila ocupada ou uma queda deixou pela metade.
    cancelled, problem = _drop_tasks(paths, peer_id, kind)
    if problem:
        raise MeshError(f"liberação retirada, mas {problem}")
    if repeated and not cancelled:
        raise MeshError(f"{kind} não está liberado para {peer_id}")


def _drop_tasks(paths: Paths, peer_id: str, kind: str | None = None) -> tuple[int, str | None]:
    """Tira da fila o que o par deixou. Se não der, elas ainda são barradas na hora de rodar."""
    try:
        return open_queue(paths).cancel_remote(peer_id, kind), None
    except (TaskError, StateError, OSError) as exc:
        return 0, f"as tarefas dele continuam na fila, sem poder rodar ({exc})"


@dataclass(frozen=True)
class Revocation:
    backup: Path | None  # cópia do authorized_keys anterior
    cancelled: int  # tarefas do par que saíram da fila
    loose: list[str]  # onde a chave continua valendo, fora do bloco do ryx
    problem: str | None  # por que a fila não foi limpa


def revoke(
    paths: Paths, home: Path, peer_id: str, command: str | None = None, now: Clock = time.time
) -> Revocation:
    """`mesh.revoke` completo: também esvazia a fila do par e diz se a chave dele sobrou solta.

    Repetir termina a limpeza da fila que tenha ficado pela metade.
    """
    repeated: AlreadyRevoked | None = None
    backup = None
    try:
        backup = pairing.revoke(paths, home, peer_id, command, now)
    except AlreadyRevoked as exc:
        repeated = exc
    cancelled, problem = _drop_tasks(paths, peer_id)
    if repeated is not None and not cancelled and problem is None:
        raise repeated
    key = parse_public_key(pairing.load_peers(paths)[peer_id]["key"])
    return Revocation(backup, cancelled, access.loose_keys(home, key), problem)


def may_run(paths: Paths, peer_id: str, kind: str) -> bool:
    """Lê o registro de novo: a revogação vale até para o pedido que já tinha passado pela porta."""
    try:
        peer = pairing.load_peers(paths).get(peer_id)
    except MeshError as exc:
        raise TaskError("não dá para conferir a liberação do par agora") from exc
    return peer is not None and peer["state"] == "AUTHORIZED" and _allowed(peer_id, peer, kind)


def _allowed(peer_id: str, peer: Mapping[str, Any], kind: str) -> bool:
    grants = peer.get("grants")
    digest = grants.get(kind) if isinstance(grants, dict) else None
    if not isinstance(digest, str) or kind not in grantable():
        return False
    plan = _grant_plan(peer_id, peer, kind)
    return decide_plan(plan, Level.L2, apply=True, approval=Approval(digest, "human")).execute


def may_help(peer_id: str, peer: Mapping[str, Any]) -> bool:
    return peer["state"] == "AUTHORIZED" and _allowed(peer_id, peer, HELP)


def may_control(peer_id: str, peer: Mapping[str, Any]) -> bool:
    return peer["state"] == "AUTHORIZED" and _allowed(peer_id, peer, SERVICES)


def powers(peer_id: str, peer: Mapping[str, Any]) -> list[str]:
    """As liberações que não são tarefa."""
    if peer["state"] != "AUTHORIZED":
        return []
    return [kind for kind in (PANEL, SERVICES, HELP, INTRODUCE) if _allowed(peer_id, peer, kind)]


def granted(peer_id: str, peer: Mapping[str, Any]) -> list[str]:
    return [kind for kind in remote_kinds() if _allowed(peer_id, peer, kind)]


# ---------------------------------------------------------------- lado que recebe


def _check_submit(body: Mapping[str, Any]) -> tuple[str, str, dict[str, Any]]:
    key, kind, args = body["key"], body["kind"], body["args"]
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        raise MeshError("chave de tarefa inválida (32 caracteres hexadecimais)")
    if not isinstance(kind, str) or not isinstance(args, dict):
        raise MeshError("submit: 'kind' precisa ser texto e 'args' um objeto")
    if len(json.dumps(args)) > MAX_ARGS_BYTES:
        raise MeshError(f"submit: args maior que {MAX_ARGS_BYTES} bytes")
    return key, kind, args


def judge_here(kind: str, measure: Measure, open_tasks: int, is_termux: bool) -> scheduler.Verdict:
    """Este nó aguenta a tarefa agora? Usa as próprias medidas, não o que outro nó disse (M7)."""
    needs = KINDS[kind].needs
    # As sondas abrem processos; só vale medir se a tarefa pede alguma capacidade.
    found = capabilities.collect(is_termux) if needs.capabilities else []
    return scheduler.judge(needs, measure(open_tasks), {cap.id: cap.state for cap in found})


def _run_submitted(
    paths: Paths, peer_id: str, body: Mapping[str, Any], measure: Measure, is_termux: bool
) -> dict[str, Any]:
    key, kind, args = _check_submit(body)
    queue = open_queue(paths)
    known = queue.find_remote(peer_id, key)
    if known is None or known["state"] not in FINAL_STATES:
        # Tarefa pronta devolve o resultado mesmo com o aparelho sem folga: não roda nada.
        others = queue.open_count(except_id=known["id"] if known else None)
        verdict = judge_here(kind, measure, others, is_termux)
        if not verdict.ok:
            why = "; ".join(reason.detail for reason in verdict.refusals)
            raise (MeshBusy if verdict.retry else MeshError)(f"este nó não aceita agora: {why}")
    task = queue.submit_remote(peer_id, key, kind, args)
    if task["state"] == RUNNING:
        queue.recover()  # execução anterior que morreu no meio: só mexe em lease vencido
        task = queue.get(task["id"])
    if task["state"] == QUEUED:
        try:
            task = queue.run_one(task["id"])
        except TaskBusy:
            raise
        except TaskError:
            task = queue.get(task["id"])  # outra conexão com a mesma chave pegou primeiro
    return {"key": key, "state": task["state"], "result": task["result"], "error": task["error"]}


def handlers(
    paths: Paths,
    version: str,
    is_termux: bool,
    profile: str = "personal",
    measure: Measure | None = None,
) -> dict[str, Handler]:
    """O que este nó atende além de ping e status."""

    def measure_here(open_tasks: int) -> scheduler.Facts:
        return measure_facts(is_termux, profile, paths.state_dir, open_tasks)

    look = measure or measure_here

    def on_capabilities(peer_id: str, peer: Mapping[str, Any], _body: object) -> dict[str, Any]:
        # Só o estado de cada capacidade: a evidência traz caminhos e versões que o par não precisa.
        try:
            open_tasks = open_queue(paths).open_count()
        except StateError as exc:
            raise MeshError("fila deste nó ilegível") from exc
        return {
            "version": version,
            "protocol": MESH_VERSION,
            "capabilities": {cap.id: cap.state for cap in capabilities.collect(is_termux)},
            "task_kinds": granted(peer_id, peer),
            "facts": look(open_tasks).as_dict(),
        }

    def on_submit(peer_id: str, peer: Mapping[str, Any], body: Mapping[str, Any]) -> dict[str, Any]:
        kind = body["kind"]
        if kind not in remote_kinds() or not _allowed(peer_id, peer, kind):
            raise MeshError(f"tarefa não liberada para este par: {printable(repr(kind))}")
        try:
            return _run_submitted(paths, peer_id, body, look, is_termux)
        except TaskBusy as exc:
            raise MeshBusy("fila deste nó ocupada ou cheia") from exc
        except TaskError as exc:
            raise MeshError(str(exc)) from exc
        except StateError as exc:
            # Repetir pode dar certo depois do conserto, e a tarefa pode já ter rodado aqui.
            raise MeshBusy("fila deste nó ilegível") from exc

    return {"capabilities": on_capabilities, "submit": on_submit}


# ---------------------------------------------------------------- arquivos do lado que chama


def _load_store(paths: Paths, name: str, what: str, empty: Any) -> Any:
    path = mesh_files(paths).root / name
    data = read_json(path, what)
    if data is None:
        return empty
    if not isinstance(data, dict) or data.get("version") != STORE_VERSION:
        raise StoreError(path, what, "formato ou versão desconhecidos")
    items = data.get("items")
    if not isinstance(items, type(empty)):
        raise StoreError(path, what, "'items' com formato inválido")
    values = items.values() if isinstance(items, dict) else items
    if not all(isinstance(value, dict) for value in values):
        raise StoreError(path, what, "item com formato inválido")
    return items


def _save_store(paths: Paths, name: str, items: Any) -> None:
    save_state(mesh_files(paths).root / name, {"version": STORE_VERSION, "items": items})


# ---------------------------------------------------------------- presença


def _load_contacts(paths: Paths) -> dict[str, dict[str, Any]]:
    """A presença vale por 2 minutos e se refaz no próximo contato: estragada, começa vazia."""
    try:
        return _load_store(paths, "contacts.json", "registro de contatos", {})
    except StoreError:
        return {}


def contact(
    paths: Paths,
    peer_id: str,
    kind: str,
    body: Mapping[str, Any] | None = None,
    now: Clock = time.time,
    caller: Caller = ssh.call,
) -> dict[str, Any]:
    """`mesh.call` que anota se o par respondeu. Recusa também conta como resposta."""
    error: LinkError | None = None
    reply: dict[str, Any] = {}
    try:
        reply = caller(paths, peer_id, kind, now=now, body=body)
    except LinkError as exc:
        error = exc
    answered = error is None or isinstance(error, RefusedError)
    # A presença é só um aviso de 2 minutos: não gravar não pode jogar a resposta fora.
    with suppress(MeshBusy, OSError), locked(mesh_files(paths)):
        contacts = _load_contacts(paths)
        seen = contacts.setdefault(peer_id, {})
        seen["tried_at"] = int(now())
        seen["answered"] = answered
        if answered:
            seen["seen_at"] = int(now())
        _save_store(paths, "contacts.json", contacts)
    if error is not None:
        raise error
    return reply


def presence(paths: Paths, peer_id: str, now: Clock = time.time) -> tuple[str, int | None]:
    """(estado, segundos desde a última resposta). Nunca visto ou medida vencida é UNKNOWN."""
    seen = _load_contacts(paths).get(peer_id, {})
    current = int(now())
    seen_at, tried_at = seen.get("seen_at"), seen.get("tried_at")
    age = current - seen_at if isinstance(seen_at, int) else None
    # Idade negativa: o relógio voltou, a medida não vale.
    if not isinstance(tried_at, int) or not 0 <= current - tried_at <= PRESENCE_TTL_S:
        return UNKNOWN, age if age is not None and age >= 0 else None
    return (ONLINE if seen.get("answered") is True else OFFLINE), age


# ---------------------------------------------------------------- fila de saída


def load_outbox(paths: Paths) -> list[dict[str, Any]]:
    items = _load_store(paths, "outbox.json", "fila de saída", [])
    for item in items:
        ok = (
            isinstance(item.get("key"), str)
            and KEY_RE.fullmatch(item["key"])
            and isinstance(item.get("peer"), str)
            and isinstance(item.get("kind"), str)
            and item["kind"] in KINDS
            and isinstance(item.get("args"), dict)
            and item.get("state") in OUTBOX_STATES
            and isinstance(item.get("expires_at"), int)
            and isinstance(item.get("attempts"), int)
            and isinstance(item.get("priority", 0), int)
        )
        if not ok:
            raise MeshError("fila de saída (outbox.json): item com formato inválido")
    return items


def check_request(paths: Paths, peer_id: str, kind: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """Valida o pedido neste nó, antes de guardar ou enviar. Devolve os argumentos normalizados."""
    peer = pairing.load_peers(paths).get(peer_id)
    if peer is None or peer["state"] != "AUTHORIZED":
        raise MeshError(f"par não autorizado: {peer_id}")
    if not isinstance(peer.get("endpoint"), dict):
        raise MeshError(
            f"par {peer_id} sem endereço: pareie com --host, --port, --user e --host-key"
        )
    if kind not in remote_kinds():
        raise MeshError(f"tarefa que não pode ser enviada: {kind!r}")
    try:
        return KINDS[kind].check_args(args)
    except TaskError as exc:
        raise MeshError(str(exc)) from exc


def enqueue(
    paths: Paths,
    peer_id: str,
    kind: str,
    args: Mapping[str, Any],
    now: Clock = time.time,
    priority: str = "normal",
) -> str:
    """Guarda o pedido antes de enviar: se cair no meio, a chave continua a mesma."""
    clean = check_request(paths, peer_id, kind, args)
    with locked(mesh_files(paths)):
        items = load_outbox(paths)
        if sum(item["state"] == PENDING for item in items) >= OUTBOX_PENDING_LIMIT:
            raise MeshError(f"fila de saída cheia ({OUTBOX_PENDING_LIMIT} pendentes)")
        key = secrets.token_hex(16)
        created = int(now())
        items.append(
            {
                "key": key,
                "peer": peer_id,
                "kind": kind,
                "args": clean,
                "state": PENDING,
                "created_at": created,
                "expires_at": created + OUTBOX_TTL_S,
                "attempts": 0,
                "priority": PRIORITIES[priority],
                "result": None,
                "error": None,
            }
        )
        done = [item["key"] for item in items if item["state"] != PENDING]
        extra = set(done[: max(0, len(done) - OUTBOX_HISTORY)])
        _save_store(paths, "outbox.json", [i for i in items if i["key"] not in extra])
    return key


def reassign(paths: Paths, key: str, peer_id: str) -> None:
    """Passa um pedido pendente para outro par. O antigo pode ter rodado: só tarefa de leitura."""
    _update(paths, key, peer=peer_id)


def cancel(paths: Paths, key: str, why: str) -> None:
    _update(paths, key, state=CANCELLED, error=why)


def _update(
    paths: Paths, key: str, sending: int = 0, answer_of: str | None = None, **values: Any
) -> dict[str, Any]:
    """Grava só por cima de item PENDING: resposta atrasada não muda um estado final.

    `sending` soma um envio ao que está no disco: outro processo pode ter contado o dele.
    `answer_of` é o par que respondeu: se o pedido já passou para outro, a resposta não vale.
    """
    with locked(mesh_files(paths)):
        items = load_outbox(paths)
        for item in items:
            if item["key"] == key:
                if item["state"] == PENDING and answer_of in (None, item["peer"]):
                    item.update(values)
                    item["attempts"] += sending
                    _save_store(paths, "outbox.json", items)
                return copy.deepcopy(item)
    raise MeshError(f"pedido não encontrado na fila de saída: {key}")


def _read_outcome(key: str, reply: Mapping[str, Any]) -> dict[str, Any]:
    """Traduz a resposta do par. Ela não é confiável: formato estranho não vira sucesso."""
    if not reply["ok"]:
        error = printable(reply.get("error"))
        return {"error": error} if reply.get("retry") is True else {"state": FAILED, "error": error}
    body = reply.get("result")
    if not isinstance(body, dict) or body.get("key") != key or body.get("state") not in STATES:
        return {"error": "resposta do par com formato inválido"}
    if body["state"] == SUCCEEDED:
        result = body.get("result")
        flat = isinstance(result, dict) and all(
            isinstance(value, (str, int)) for value in result.values()
        )
        if not flat or len(result) > MAX_RESULT_FIELDS:
            return {"state": FAILED, "error": "resultado do par com formato inválido"}
        clean = {
            printable(name): printable(value) if isinstance(value, str) else value
            for name, value in result.items()
        }
        return {"state": SUCCEEDED, "result": clean, "error": None}
    if body["state"] in FINAL_STATES:
        return {"state": FAILED, "error": printable(body.get("error") or body["state"])}
    return {"error": f"ainda {body['state']} no par"}


def deliver(
    paths: Paths, key: str, now: Clock = time.time, caller: Caller = ssh.call
) -> tuple[dict[str, Any], bool]:
    """Tenta entregar um pedido. Devolve (pedido, o par respondeu?). O envio é feito sem trava."""
    item = next((i for i in load_outbox(paths) if i["key"] == key), None)
    if item is None:
        raise MeshError(f"pedido não encontrado na fila de saída: {key}")
    if item["state"] != PENDING:
        return item, True
    if now() >= item["expires_at"]:
        why = "prazo vencido sem nenhum envio"
        if item["attempts"]:
            why = "prazo vencido sem confirmação: pode ter rodado no par"
        return _update(paths, key, state=EXPIRED, error=why), True
    if item["attempts"] >= OUTBOX_MAX_ATTEMPTS:
        why = f"limite de {OUTBOX_MAX_ATTEMPTS} envios sem confirmação: pode ter rodado no par"
        return _update(paths, key, state=EXPIRED, error=why), True
    # Conta antes de enviar: se este processo morrer no meio, fica registrado que houve envio.
    item = _update(paths, key, sending=1)
    if item["state"] != PENDING:  # cancelado ou concluído por outro processo depois da leitura
        return item, True
    peer = item["peer"]
    body = {"key": key, "kind": item["kind"], "args": item["args"]}
    try:
        reply = contact(paths, peer, "submit", body, now, caller)
    except LinkError as exc:
        return _update(paths, key, answer_of=peer, error=str(exc)), False
    except SetupError:  # nada saiu daqui: não conta como envio
        _update(paths, key, sending=-1)
        raise
    except (MeshBusy, StoreError):  # nada a concluir sobre o pedido: continua pendente
        raise
    except MeshError as exc:  # par revogado ou sem endereço deste lado: repetir não resolve
        return _update(paths, key, answer_of=peer, state=FAILED, error=str(exc)), True
    return _update(paths, key, answer_of=peer, **_read_outcome(key, reply)), True


def sync(paths: Paths, now: Clock = time.time, caller: Caller = ssh.call) -> list[dict[str, Any]]:
    """Reenvia o que está pendente: prioridade maior primeiro, depois o mais antigo.

    Par que não respondeu, ou que já gastou o tempo dele, fica para a próxima rodada: um par ruim
    atrasa os outros no máximo PEER_BUDGET_S mais uma chamada.
    """
    silent: set[str] = set()
    spent: dict[str, float] = {}
    touched = []
    waiting = [item for item in load_outbox(paths) if item["state"] == PENDING]
    for item in sorted(waiting, key=lambda item: -item.get("priority", 0)):
        if item["peer"] in silent and now() < item["expires_at"]:
            touched.append(item)
            continue
        started, peer = time.monotonic(), item["peer"]
        current, answered = deliver(paths, item["key"], now, caller)
        spent[peer] = spent.get(peer, 0.0) + time.monotonic() - started
        if not answered or spent[peer] > PEER_BUDGET_S:
            silent.add(peer)
        touched.append(current)
    return touched


def open_queue(paths: Paths) -> TaskQueue:
    """A fila deste nó. Tarefa de arquivo só lê a pasta de config."""

    def allow(peer: str, kind: str) -> bool:
        from ryx.network import mesh_tasks

        return mesh_tasks.may_run(paths, peer, kind)

    return TaskQueue(
        paths.state_dir / QUEUE_FILE,
        root=paths.config_dir,
        owner=f"pid-{os.getpid()}",
        allow=allow,
    )
