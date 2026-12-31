"""Fila persistente de tarefas limitadas (v2.1 §7 e fase 1).

Máquina de estados:
CREATED → VALIDATED → QUEUED → RUNNING → SUCCEEDED/FAILED, e CANCELLED a partir de QUEUED.

Uma tarefa RUNNING tem lease (prazo). Se o processo morre no meio, o lease vence e `recover`
devolve a tarefa à fila (retry limitado) ou a marca FAILED. Resultado que chega depois do lease
ou depois de uma recuperação é descartado: nunca é gravado por cima do estado de quem a
recuperou.

Garantia: no máximo uma reivindicação por vez (trava `tasks.lock` em cada alteração).
Execução é pelo menos uma vez; as tarefas embutidas são só leitura, então repetir não muda nada.

Tarefa vinda de outro nó (`submit_remote`) traz uma chave escolhida por quem envia: a mesma chave do
mesmo par devolve o registro que já existe, enquanto ele estiver entre os últimos REMOTE_HISTORY.
"""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ryx.core import capabilities
from ryx.core.locks import LockBusy, exclusive
from ryx.core.state import StateError, save_state
from ryx.work.kinds import FINAL_ERRNOS, KINDS, Kind, TaskError

STATE_VERSION = 1
HISTORY_LIMIT = 20
LOCK_NAME = "tasks.lock"
QUEUE_FILE = "tasks.json"
FINISH_WAIT_S = 5.0  # quem já executou espera a trava: desistir jogaria o resultado fora
CLAIM_WAIT_S = 5.0  # quem vai rodar também: desistir pularia a tarefa sem aviso
# Por par: tarefas remotas ainda abertas (contrapressão) e já terminadas que ficam guardadas.
REMOTE_ACTIVE = 10
REMOTE_HISTORY = 50

NOT_ALLOWED = "o par não tem mais liberação para esta tarefa"

CREATED = "CREATED"
VALIDATED = "VALIDATED"
QUEUED = "QUEUED"
RUNNING = "RUNNING"
SUCCEEDED = "SUCCEEDED"
FAILED = "FAILED"
CANCELLED = "CANCELLED"
STATES = (CREATED, VALIDATED, QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED)
FINAL_STATES = (SUCCEEDED, FAILED, CANCELLED)

TRANSITIONS: dict[str, frozenset[str]] = {
    CREATED: frozenset({VALIDATED, FAILED}),
    VALIDATED: frozenset({QUEUED, FAILED}),
    QUEUED: frozenset({RUNNING, CANCELLED}),
    # RUNNING → QUEUED é a recuperação (lease vencido com tentativas restantes) ou nova tentativa.
    RUNNING: frozenset({SUCCEEDED, FAILED, QUEUED}),
    SUCCEEDED: frozenset(),
    FAILED: frozenset(),
    CANCELLED: frozenset(),
}


class TaskBusy(TaskError):
    """Recusa passageira (fila travada ou cheia): repetir mais tarde pode dar certo."""


def request_digest(kind: str, args: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps([kind, args], sort_keys=True).encode("ascii")).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.isoformat()


def _move(task: dict[str, Any], to: str, now: datetime, why: str) -> None:
    source = task["state"]
    if to not in TRANSITIONS[source]:
        raise TaskError(f"transição inválida: {source} → {to}")
    task["history"] = (task["history"] + [{"at": _iso(now), "from": source, "to": to, "why": why}])[
        -HISTORY_LIMIT:
    ]
    task["state"] = to
    task["updated_at"] = _iso(now)
    if to != RUNNING:
        task["lease_until"] = None
        task["owner"] = None


def _aware(raw: object) -> datetime:
    """Data gravada pela fila; sem fuso não dá para comparar com o relógio."""
    moment = datetime.fromisoformat(raw) if isinstance(raw, str) else None
    if moment is None or moment.tzinfo is None:
        raise ValueError(f"data inválida: {raw!r}")
    return moment


def _well_formed(task: object) -> bool:
    if not isinstance(task, dict):
        return False
    origin = task.get("origin")
    try:
        for name in ("created_at", "updated_at"):
            _aware(task.get(name))
        if task.get("state") == RUNNING:
            _aware(task.get("lease_until"))
    except ValueError:
        return False
    return (
        all(isinstance(task.get(name), str) for name in ("id", "kind"))
        and task.get("state") in STATES
        and isinstance(task.get("args"), dict)
        and isinstance(task.get("history"), list)
        and all(
            isinstance(step, dict) and all(name in step for name in ("at", "from", "to", "why"))
            for step in task["history"]
        )
        and all(isinstance(task.get(name), int) for name in ("attempts", "max_attempts"))
        and all(name in task for name in ("lease_until", "owner", "result", "error"))
        and isinstance(task["result"], (dict, type(None)))
        and (
            origin is None
            or (
                isinstance(origin, dict)
                and all(isinstance(origin.get(name), str) for name in ("peer", "key"))
            )
        )
    )


def _lease_over(task: Mapping[str, Any], now: datetime) -> bool:
    """O prazo venceu, ou o relógio voltou tanto que ele não venceria tão cedo.

    `updated_at` de tarefa RUNNING é a hora da reivindicação. Relógio que volta menos que um prazo
    é tolerado: o dono pode estar vivo, e a espera cresce no máximo esse tanto.
    """
    lease, claimed = _aware(task["lease_until"]), _aware(task["updated_at"])
    return lease < now or claimed - now > lease - claimed


def _find(data: dict[str, Any], task_id: str) -> dict[str, Any]:
    for task in data["tasks"]:
        if task["id"] == task_id:
            return task
    raise TaskError(f"tarefa não encontrada: {task_id}")


def _kind(name: str) -> Kind:
    kind = KINDS.get(name)
    if kind is None:
        raise TaskError(f"tipo de tarefa desconhecido: {name} (tipos: {', '.join(sorted(KINDS))})")
    return kind


def _append(
    data: dict[str, Any], kind: Kind, raw_args: Mapping[str, Any], now: datetime
) -> dict[str, Any]:
    """Cria o registro e leva até QUEUED, ou até FAILED se o argumento for recusado."""
    task: dict[str, Any] = {
        "id": uuid.uuid4().hex[:12],
        "kind": kind.name,
        "args": {},
        "state": CREATED,
        "attempts": 0,
        "max_attempts": kind.max_attempts,
        "created_at": _iso(now),
        "updated_at": _iso(now),
        "lease_until": None,
        "owner": None,
        "result": None,
        "error": None,
        "history": [],
    }
    data["tasks"].append(task)
    try:
        task["args"] = kind.check_args(raw_args)
    except TaskError as exc:
        _move(task, FAILED, now, "argumento recusado")
        task["error"] = str(exc)
        return task
    _move(task, VALIDATED, now, "argumento válido")
    _move(task, QUEUED, now, "enfileirada")
    return task


class TaskQueue:
    """Fila em `path` (JSON, escrita atômica).

    `root` é a única pasta que tarefas de arquivo podem ler. `allow` diz se um par ainda pode rodar
    um tipo aqui; é conferido logo antes de cada execução de tarefa que veio de outro nó.
    """

    def __init__(
        self,
        path: Path,
        root: Path,
        owner: str,
        now: Callable[[], datetime] = capabilities.utcnow,
        allow: Callable[[str, str], bool] | None = None,
    ) -> None:
        self.path = path
        self.root = root
        self.owner = owner
        self.now = now
        self.allow = allow

    # ---- armazenamento -------------------------------------------------------------------------

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": STATE_VERSION, "tasks": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError) as exc:
            raise StateError(
                f"{self.path}: fila ilegível ({exc}). Mova o arquivo e rode de novo."
            ) from exc
        if not isinstance(data, dict) or not isinstance(data.get("version"), int):
            raise StateError(f"{self.path}: formato de fila desconhecido")
        if data["version"] > STATE_VERSION:
            raise StateError(
                f"{self.path}: fila de versão {data['version']} é mais nova que este ryx"
            )
        tasks = data.get("tasks")
        if not isinstance(tasks, list) or not all(map(_well_formed, tasks)):
            raise StateError(f"{self.path}: lista de tarefas inválida")
        return data

    @contextmanager
    def _locked(self, wait_s: float) -> Iterator[None]:
        try:
            with exclusive(self.path.with_name(LOCK_NAME), wait_s):
                yield
        except LockBusy as exc:
            raise TaskBusy(f"outra operação da fila está em andamento; {exc}") from exc

    def _mutate(
        self, change: Callable[[dict[str, Any], datetime], Any], wait_s: float = 0.0
    ) -> Any:
        """Lê, aplica `change` e grava. Se `change` levantar, nada é gravado."""
        with self._locked(wait_s):
            data = self._read()
            result = change(data, self.now())
            save_state(self.path, data)
            return result

    # ---- operações -----------------------------------------------------------------------------

    def submit(self, kind_name: str, raw_args: Mapping[str, Any]) -> dict[str, Any]:
        """Registra a tarefa.

        Argumento inválido fica registrado como FAILED (trilha de auditoria).
        """
        kind = _kind(kind_name)

        def change(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            return copy.deepcopy(_append(data, kind, raw_args, now))

        return self._mutate(change)

    def submit_remote(
        self, peer: str, key: str, kind_name: str, raw_args: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Registra a tarefa de um par, ou devolve a que ele já enviou com a mesma chave."""
        kind = _kind(kind_name)
        if not kind.read_only:
            raise TaskError(f"tarefa {kind.name} tem efeito e não é aceita de outro nó")

        def change(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            digest = request_digest(kind.name, raw_args)
            mine = [t for t in data["tasks"] if (t.get("origin") or {}).get("peer") == peer]
            for task in mine:
                if task["origin"]["key"] == key:
                    # Tarefa gravada antes do digest guardava os argumentos no lugar dele.
                    before = task["origin"].get("digest") or request_digest(
                        task["kind"], task["origin"].get("args", {})
                    )
                    if before != digest:
                        raise TaskError("chave de tarefa já usada com outro pedido")
                    return copy.deepcopy(task)
            if sum(t["state"] not in FINAL_STATES for t in mine) >= REMOTE_ACTIVE:
                raise TaskBusy(f"fila cheia para este par (máximo {REMOTE_ACTIVE} abertas)")
            task = _append(data, kind, raw_args, now)
            task["origin"] = {"peer": peer, "key": key, "digest": digest}
            # Na ordem de chegada, não pela data: relógio que volta faria sair a chave mais nova.
            done = [t for t in mine if t["state"] in FINAL_STATES]
            extra = {t["id"] for t in done[: max(0, len(done) + 1 - REMOTE_HISTORY)]}
            data["tasks"] = [t for t in data["tasks"] if t["id"] not in extra]
            return copy.deepcopy(task)

        return self._mutate(change)

    def find_remote(self, peer: str, key: str) -> dict[str, Any] | None:
        for task in self._read()["tasks"]:
            origin = task.get("origin") or {}
            if origin.get("peer") == peer and origin.get("key") == key:
                return copy.deepcopy(task)
        return None

    def open_count(self, except_id: str | None = None) -> int:
        """Tarefas que ocupam vaga. A que morreu no meio e passou do prazo não ocupa mais."""
        now = self.now()
        return sum(
            task["id"] != except_id
            and task["state"] not in FINAL_STATES
            and not (task["state"] == RUNNING and _lease_over(task, now))
            for task in self._read()["tasks"]
        )

    def list_tasks(self) -> list[dict[str, Any]]:
        return sorted(self._read()["tasks"], key=lambda t: t["created_at"])

    def get(self, task_id: str) -> dict[str, Any]:
        return copy.deepcopy(_find(self._read(), task_id))

    def cancel(self, task_id: str) -> dict[str, Any]:
        def change(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            task = _find(data, task_id)
            if task["state"] != QUEUED:
                raise TaskError(f"só cancela tarefa na fila; estado atual: {task['state']}")
            _move(task, CANCELLED, now, "cancelada pelo usuário")
            return copy.deepcopy(task)

        return self._mutate(change)

    def cancel_remote(self, peer: str, kind_name: str | None = None) -> int:
        """Cancela o que esse par deixou na fila. O que já está rodando termina ou vence."""

        def change(data: dict[str, Any], now: datetime) -> int:
            count = 0
            for task in data["tasks"]:
                mine = (task.get("origin") or {}).get("peer") == peer
                if mine and task["state"] == QUEUED and kind_name in (None, task["kind"]):
                    _move(task, CANCELLED, now, "liberação do par retirada")
                    task["error"] = NOT_ALLOWED
                    count += 1
            return count

        if not self.path.exists():
            return 0
        return self._mutate(change, FINISH_WAIT_S)

    def recover(self) -> list[str]:
        """Devolve à fila (ou marca FAILED) as tarefas RUNNING com lease vencido (`_lease_over`).

        Lease vivo não é tocado.
        """

        def change(data: dict[str, Any], now: datetime) -> list[str]:
            recovered: list[str] = []
            for task in data["tasks"]:
                if task["state"] != RUNNING or not _lease_over(task, now):
                    continue
                if task["attempts"] < task["max_attempts"]:
                    _move(task, QUEUED, now, "interrompida: lease vencido, nova tentativa")
                else:
                    _move(task, FAILED, now, "interrompida sem tentativas restantes")
                    task["error"] = "interrompida após o limite de tentativas"
                recovered.append(task["id"])
            return recovered

        return self._mutate(change)

    def run_one(self, task_id: str) -> dict[str, Any]:
        """Roda uma tarefa.

        Já SUCCEEDED devolve o registro: entrega duplicada não repete a execução. Tarefa de par que
        perdeu a liberação vira CANCELLED sem rodar.
        """
        claim = self._claim(task_id)
        if claim["already_done"]:
            return claim["task"]
        kind = KINDS[claim["kind"]]
        try:
            outcome: tuple[str, dict[str, Any] | None, str | None] = (
                "ok",
                kind.execute(self.root, claim["args"]),
                None,
            )
        except TaskError as exc:
            outcome = ("fail", None, str(exc))
        except OSError as exc:
            status = "fail" if exc.errno in FINAL_ERRNOS else "transient"
            outcome = (status, None, f"erro de leitura: {exc.strerror or 'desconhecido'}")
        except KeyboardInterrupt:
            # Volta para a fila já, sem esperar o lease. Se nem isso der, o lease resolve depois.
            why = "interrompida antes de terminar"
            with suppress(TaskError, StateError, OSError):
                self._finish(task_id, claim["attempts"], ("transient", None, why))
            raise
        except Exception as exc:  # registro mexido à mão, por exemplo: não pode parar as outras
            outcome = ("fail", None, f"erro interno ({type(exc).__name__})")
        try:
            return self._finish(task_id, claim["attempts"], outcome)
        except KeyboardInterrupt:
            # O trabalho está feito: grava antes de sair. Se já tinha gravado, a segunda é recusada.
            with suppress(TaskError, StateError, OSError):
                self._finish(task_id, claim["attempts"], outcome)
            raise

    def run_pending(self) -> list[dict[str, Any]]:
        """Recupera o que ficou para trás e roda tudo que está na fila, em ordem de criação."""
        self.recover()
        finished: list[dict[str, Any]] = []
        for task in self.list_tasks():
            if task["state"] != QUEUED:
                continue
            try:
                finished.append(self.run_one(task["id"]))
            except TaskBusy:
                raise  # trava presa por muito tempo: dizer, em vez de pular o resto calado
            except TaskError:
                continue  # outra execução pegou primeiro, ou o tipo não existe neste ryx
        return finished

    # ---- etapas internas de run_one ------------------------------------------------------------

    def _claim(self, task_id: str) -> dict[str, Any]:
        def change(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            task = _find(data, task_id)
            if task["state"] == SUCCEEDED:
                return {"already_done": True, "task": copy.deepcopy(task)}
            if task["state"] != QUEUED:
                raise TaskError(f"tarefa não está na fila; estado atual: {task['state']}")
            kind = _kind(task["kind"])
            origin = task.get("origin")
            if origin and self.allow is not None and not self.allow(origin["peer"], kind.name):
                _move(task, CANCELLED, now, "liberação do par retirada")
                task["error"] = NOT_ALLOWED
                return {"already_done": True, "task": copy.deepcopy(task)}
            _move(task, RUNNING, now, "reivindicada")
            task["attempts"] += 1
            task["owner"] = self.owner
            task["lease_until"] = _iso(now + timedelta(seconds=kind.max_runtime_seconds))
            return {
                "already_done": False,
                "kind": task["kind"],
                "args": copy.deepcopy(task["args"]),
                "attempts": task["attempts"],
            }

        return self._mutate(change, CLAIM_WAIT_S)

    def _finish(
        self,
        task_id: str,
        attempt: int,
        outcome: tuple[str, dict[str, Any] | None, str | None],
    ) -> dict[str, Any]:
        status, result, error = outcome

        def change(data: dict[str, Any], now: datetime) -> dict[str, Any]:
            task = _find(data, task_id)
            if (
                task["state"] != RUNNING
                or task["attempts"] != attempt
                or task["owner"] != self.owner
            ):
                raise TaskError(
                    "reivindicação perdida (recuperada por outro processo): resultado descartado"
                )
            # Antes do prazo de propósito: `recover` também devolve à fila a que passou dele.
            if status == "transient" and task["attempts"] < task["max_attempts"]:
                _move(task, QUEUED, now, "falha transitória, nova tentativa")
                task["error"] = error
            elif _aware(task["lease_until"]) < now:
                _move(task, FAILED, now, "lease vencido antes do fim")
                task["error"] = "tempo esgotado: resultado descartado"
            elif status == "ok":
                _move(task, SUCCEEDED, now, "concluída")
                task["result"] = result
            else:
                _move(task, FAILED, now, "falhou")
                task["error"] = error
            return copy.deepcopy(task)

        return self._mutate(change, FINISH_WAIT_S)
