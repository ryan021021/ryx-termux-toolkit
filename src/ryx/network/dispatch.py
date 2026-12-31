"""Junta o agendador, o mesh e a fila: pergunta aos nós, escolhe e entrega (v2.1 fase 3).

As medidas são pedidas na hora da escolha e não ficam guardadas: não existe medida velha para usar.
Nó que não responde, não liberou a tarefa ou não pode receber o dado sai da lista com o motivo.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from ryx.core.paths import Paths
from ryx.core.text import printable
from ryx.network import mesh_tasks, pairing, ssh
from ryx.network.errors import LinkError, MeshError
from ryx.network.identity import load_identity
from ryx.network.mesh_tasks import Caller, Measure, open_queue
from ryx.network.meshstore import Clock
from ryx.work import scheduler
from ryx.work.facts import measure_facts
from ryx.work.kinds import KINDS, TaskError
from ryx.work.scheduler import Candidate, excluded
from ryx.work.taskqueue import CANCELLED, TaskBusy

LOCAL_ID = "local"
MAX_PLACEMENTS = 3


def portable_kinds() -> list[str]:
    """Tipos cuja entrada viaja com o pedido. Os outros dependem do aparelho e não são agendados."""
    return sorted(name for name, kind in KINDS.items() if kind.portable and kind.read_only)


@dataclass(frozen=True)
class Node:
    """Este nó, para o agendador."""

    paths: Paths
    is_termux: bool
    profile: str
    measure: Measure | None = None

    def look(self, open_tasks: int) -> scheduler.Facts:
        if self.measure is not None:
            return self.measure(open_tasks)
        return measure_facts(self.is_termux, self.profile, self.paths.state_dir, open_tasks)


def _here(node: Node, kind: str) -> Candidate:
    identity = load_identity(node.paths)
    facts = node.look(open_queue(node.paths).open_count())
    verdict = mesh_tasks.judge_here(kind, lambda _open: facts, 0, node.is_termux)
    name = identity.node_id if identity else LOCAL_ID
    return Candidate(name, "este nó", True, facts, verdict)


def _ask(
    node: Node, peer_id: str, peer: dict[str, Any], kind: str, now: Clock, caller: Caller
) -> Candidate:
    name = peer["name"]
    if not isinstance(peer.get("endpoint"), dict):
        return excluded(peer_id, name, "rede", "par sem endereço")
    if mesh_tasks.presence(node.paths, peer_id, now)[0] == mesh_tasks.OFFLINE:
        return excluded(peer_id, name, "rede", "não respondeu há pouco", True)
    try:
        reply = mesh_tasks.contact(node.paths, peer_id, "capabilities", None, now, caller)
    except LinkError as exc:
        return excluded(peer_id, name, "rede", str(exc), True)
    if not reply["ok"]:
        why = printable(reply.get("error"))
        return excluded(
            peer_id, name, "recusa", f"o par recusou: {why}", reply.get("retry") is True
        )
    body = reply.get("result")
    if not isinstance(body, dict):
        return excluded(peer_id, name, "recusa", "resposta do par com formato inválido")
    kinds, found = body.get("task_kinds"), body.get("capabilities")
    if not isinstance(kinds, list) or kind not in kinds:
        return excluded(peer_id, name, "permissão", f"o par não liberou {kind} para este nó")
    facts = scheduler.read_facts(body.get("facts"))
    states = found if isinstance(found, dict) else {}
    states = {key: value for key, value in states.items() if isinstance(value, str)}
    verdict = scheduler.judge(KINDS[kind].needs, facts, states)
    return Candidate(peer_id, name, False, facts, verdict)


def survey(
    node: Node, kind: str, share: bool, now: Clock = time.time, caller: Caller = ssh.call
) -> list[Candidate]:
    """Avalia este nó e cada par autorizado. Sem `share`, nenhum par é sequer consultado."""
    if kind not in portable_kinds():
        raise MeshError(f"{kind} depende do aparelho onde roda e não pode ser agendada")
    found = [_here(node, kind)]
    peers = pairing.load_peers(node.paths)
    for peer_id in sorted(peers):
        peer = peers[peer_id]
        if peer["state"] != "AUTHORIZED":
            continue
        if not share:
            why = "o conteúdo não sai deste nó sem --share"
            found.append(excluded(peer_id, peer["name"], "dado", why))
            continue
        found.append(_ask(node, peer_id, peer, kind, now, caller))
    return found


@dataclass(frozen=True)
class Outcome:
    """Onde a tarefa foi parar. `record` é da fila local ou da fila de saída, conforme `local`."""

    chosen: Candidate
    record: dict[str, Any]
    skipped: tuple[str, ...]  # nós tentados antes, com o motivo

    @property
    def local(self) -> bool:
        return self.chosen.local


def _run_here(paths: Paths, kind: str, args: dict[str, Any]) -> dict[str, Any]:
    queue = open_queue(paths)
    task = queue.submit(kind, args)
    if task["state"] != "QUEUED":
        return task
    try:
        return queue.run_one(task["id"])
    except TaskError:
        # Já está na fila deste nó: outro processo a pegou ou a rodará depois. Tratar como recusa
        # mandaria a mesma tarefa também a outro nó.
        task = queue.get(task["id"])
        if task["state"] == CANCELLED:
            raise
        return task


def place(
    node: Node,
    kind: str,
    args: dict[str, Any],
    ranked: Sequence[Candidate],
    priority: str = "normal",
    now: Clock = time.time,
    caller: Caller = ssh.call,
    run_here: Callable[[Paths, str, dict[str, Any]], dict[str, Any]] = _run_here,
) -> Outcome:
    """Entrega ao melhor; se ele não responder ou estiver ocupado, passa ao próximo (até 3).

    Um par que ficou para trás pode ter rodado sem a resposta chegar. Só tarefa de leitura é
    agendada, então rodar em dois nós não muda nada em nenhum deles.
    """
    paths, key = node.paths, None
    skipped: list[str] = []
    last: tuple[Candidate, dict[str, Any]] | None = None
    for candidate in ranked[:MAX_PLACEMENTS]:
        if candidate.local:
            try:
                record = run_here(paths, kind, args)
            except TaskBusy as exc:
                skipped.append(f"{candidate.name}: {exc}")
                continue
            except TaskError as exc:
                raise MeshError(str(exc)) from exc
            if key is not None:
                mesh_tasks.cancel(paths, key, "feita neste nó")
            return Outcome(candidate, record, tuple(skipped))
        if key is None:
            key = mesh_tasks.enqueue(paths, candidate.node_id, kind, args, now, priority)
        else:
            mesh_tasks.reassign(paths, key, candidate.node_id)
        record, _answered = mesh_tasks.deliver(paths, key, now, caller)
        if record["state"] != mesh_tasks.PENDING:
            return Outcome(candidate, record, tuple(skipped))
        skipped.append(f"{candidate.name}: {record['error']}")
        last = (candidate, record)
    if last is None:
        raise MeshError("nenhum nó aceitou a tarefa agora: " + "; ".join(skipped))
    return Outcome(last[0], last[1], tuple(skipped[:-1]))
