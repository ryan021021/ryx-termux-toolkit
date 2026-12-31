"""O estado da tela e o trabalho fora dela: ler, esperar, avisar."""

from __future__ import annotations

import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ryx.core import capabilities
from ryx.dashboard.service import Service, readings
from ryx.dashboard.service.base import PULSES
from ryx.dashboard.service.readings import KNOWN_ERRORS
from ryx.terminal import screen_bits as bits
from ryx.terminal.screen_map import HUB, LOG, NAMES, TALK
from ryx.terminal.term import Line, Span, cut, fill

REFRESH_S, PULSE_S, WATCH_S, NOTICE_S = 30.0, 4.0, 0.5, 7.0
UPDATES_S = 1800.0  # o apt demora no celular


@dataclass
class Sheet:
    """O que abre por cima da seção. `draw` lê o estado de agora, então a folha se atualiza."""

    name: str
    draw: Callable[[int], list[Line]]


@dataclass
class Act:
    """Uma ação da lista: os campos, a execução e o erro, se houver."""

    item: Mapping[str, Any]
    given: dict[str, str]
    job: dict[str, Any] | None = None
    error: str = ""
    mine: bool = True  # False: só olhando uma execução antiga
    more: bool = False  # mostra também o que é opcional

    def item_optional(self, name: str) -> bool:
        return any(x["name"] == name and x["optional"] for x in self.item["fields"])

    @property
    def planned(self) -> bool:
        job = self.job
        done = job is not None and job["mode"] == "simulate" and job["state"] == "DONE"
        return done and self.mine


@dataclass
class Ready:
    name: str
    then: Callable[[Any], None]
    fail: Callable[[str], None]
    found: Any = None
    error: str | None = None


def _thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True).start()


@dataclass
class Core:
    service: Service
    local_touch: bool = False  # no app do Termux, com o toque ligado o teclado não abre
    spawn: Callable[[Callable[[], None]], None] = _thread
    clock: Callable[[], float] = time.monotonic
    now: Callable[[], datetime] = capabilities.utcnow

    done: bool = False
    tab: int = 0
    state: dict[str, Any] = field(default_factory=dict)
    pulse: dict[str, Any] = field(default_factory=dict)
    pulses: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=PULSES))
    jobs: list[dict[str, Any]] = field(default_factory=list)
    catalog: list[dict[str, Any]] | None = None
    chat: dict[str, Any] = field(default_factory=lambda: {"busy": None, "messages": []})
    chosen: str = ""
    ticks: dict[str, bool] = field(default_factory=dict)
    texts: dict[str, str] = field(default_factory=dict)
    typing: str = ""  # o campo que está recebendo as teclas
    source: str = ""
    log_lines: dict[str, Any] | None = None
    hub: dict[str, dict[str, Any]] = field(default_factory=dict)  # as leituras de `HUB`
    where: tuple[str, str] = ("", "")  # estante e pasta abertas
    talk_tab: int = TALK
    sheets: list[Sheet] = field(default_factory=list)

    _ready: queue.SimpleQueue[Ready] = field(default_factory=queue.SimpleQueue)
    _waiting: set[str] = field(default_factory=set)
    _next: dict[str, float] = field(default_factory=dict)
    _acts: list[Act] = field(default_factory=list)
    _notice: tuple[str, bool, float] = ("", False, 0.0)
    _warned: bool = False
    _focus: str = ""
    _order: list[tuple[str, int, int]] = field(default_factory=list)  # (chave, linha, coluna)
    _press: dict[str, Callable[[], None]] = field(default_factory=dict)
    _spots: list[tuple[int, int, int, Callable[[], None], str]] = field(default_factory=list)
    _scroll: dict[str, int] = field(default_factory=dict)
    _follow: bool = False
    _bottom: bool = False  # a próxima pintura desce até o fim (mensagem nova)
    _page: int = 1

    # ---- trabalho fora da tela -----------------------------------------------------------------

    def call(
        self,
        name: str,
        work: Callable[[], Any],
        then: Callable[[Any], None],
        fail: Callable[[str], None] | None = None,
    ) -> None:
        """Um de cada nome por vez. `then` e `fail` rodam em `tick`, na thread da tela."""
        if name in self._waiting:
            return
        self._waiting.add(name)
        ready = Ready(name, then, fail or self._complain)

        def run() -> None:
            try:
                ready.found = work()
            except (*KNOWN_ERRORS, OSError) as exc:
                ready.error = str(readings.clean(str(exc)))
            except Exception as exc:
                self.service.ctx.logger.error("tela: erro interno (%s)", type(exc).__name__)
                ready.error = "erro interno; veja o ryx.log"
            self._ready.put(ready)

        self.spawn(run)

    def _complain(self, error: str) -> None:
        self.say(f"Não deu certo: {error}", bad=True)

    def say(self, said: str, bad: bool = False) -> None:
        self._notice = (said, bad, self.clock() + NOTICE_S)

    def _due(self, name: str, every: float) -> bool:
        if self.clock() < self._next.get(name, 0.0):
            return False
        self._next[name] = self.clock() + every
        return True

    @property
    def busy(self) -> bool:
        return bool(self._waiting) or bool(self.chat["busy"]) or bool(self._running())

    @property
    def touch(self) -> bool:
        """Escrevendo no próprio celular, o toque volta ao Termux, que abre o teclado."""
        return not (self.local_touch and self.typing)

    def _running(self) -> list[Act]:
        return [act for act in self._acts if act.job and act.job["state"] == "RUNNING"]

    def tick(self) -> None:
        while True:
            try:
                ready = self._ready.get_nowait()
            except queue.Empty:
                break
            self._waiting.discard(ready.name)
            if ready.error is None:
                ready.then(ready.found)
            else:
                ready.fail(ready.error)
        if self._due("state", REFRESH_S):
            self.refresh()
        if self._due("pulse", PULSE_S):
            self.call("pulse", self.service.pulse, self._beat, lambda _error: None)
        if self.catalog is None and self._due("catalog", REFRESH_S):
            self._load_catalog()
        if self.chat["busy"] and self._due("chat", WATCH_S):
            self.call("chat", self.service.conversation, self._heard)
        for act in self._running():
            assert act.job is not None  # noqa: S101 — `_running` já conferiu
            job_id = act.job["id"]
            if self._due(f"job {job_id}", WATCH_S):
                self.call(f"job {job_id}", lambda j=job_id: self.service.job(j), self._watch(act))

    def refresh(self) -> None:
        self._next["state"] = self.clock() + REFRESH_S
        self.call("state", self.service.snapshot, self._arrived)
        if self.tab == LOG:
            self._load_log()
        self._load_hub()

    def _load_hub(self) -> None:
        """Só lê o que a seção aberta mostra."""
        name = HUB.get(NAMES[self.tab])
        if name is None:
            return
        service = self.service
        reads = {
            "shop": service.store_state,
            "crew": service.agents_state,
            "bots": service.bots_state,
            "accounts": service.accounts_state,
            "projects": service.projects_state,
            "files": service.files_state,
        }
        self._read(name, reads[name])
        if name == "files":
            shelf, path = self.where
            self.open_folder(shelf or "arquivos", path)

    def _read(self, name: str, read: Callable[[], dict[str, Any]]) -> None:
        def then(found: dict[str, Any]) -> None:
            self.hub[name] = {"status": "ok", **found}
            if name == "shop" and found["ready"] and self._due("updates", UPDATES_S):
                self._read("updates", self.service.store_updates)

        def fail(error: str) -> None:
            self.hub[name] = {"status": "error", "detail": error}

        self.call(name, read, then, fail)

    def _arrived(self, found: dict[str, Any]) -> None:
        self.state = found
        if not self.chosen:
            chosen = [x["name"] for x in found["ai"].get("adapters", []) if x["chosen"]]
            self.chosen = chosen[0] if chosen else ""

    def _beat(self, found: dict[str, Any]) -> None:
        self.pulse = found
        percent = bits.used(found["memory_free_mb"], found["memory_total_mb"])
        self.pulses.append({"at": found["at"], "memory": percent, "cpu": found["cpu_percent"]})

    def _load_catalog(self) -> None:
        def then(found: dict[str, Any]) -> None:
            self.catalog = found["items"]

        self.call("catalog", self.service.actions, then)

    def _load_jobs(self) -> None:
        def then(found: dict[str, Any]) -> None:
            self.jobs = found["items"]

        self.call("jobs", self.service.job_list, then)

    def peer_name(self, peer_id: str) -> str:
        for peer in self.state.get("mesh", {}).get("peers", []):
            if peer["id"] == peer_id:
                return str(peer["name"])
        return peer_id

    def adapter(self) -> Mapping[str, Any] | None:
        for item in self.state.get("ai", {}).get("adapters", []):
            if item["name"] == self.chosen:
                return item
        return None

    def doing(
        self, action: str, label: str, tone: str = "text", given: dict[str, str] | None = None
    ) -> Span:
        key = f"go:{action}:{','.join((given or {}).values())}"
        return bits.button(key, label, lambda: self.open_action(action, given), tone)

    def tick_box(self, name: str, label: str) -> Span:
        on = self.ticks.get(name, False)

        def flip() -> None:
            self.ticks[name] = not on

        mark = "[x]" if on else "[ ]"
        return bits.button(f"tick:{name}", f"{mark} {label}", flip, "accent" if on else "text")

    def field(self, name: str, hint: str, columns: int) -> Line:
        """Campo de uma linha. Com o cursor, mostra o fim do que foi digitado."""
        typed, on = self.texts.get(name, ""), self.typing == name

        def start() -> None:
            self.typing = name

        shown = bits.short(typed, columns - 4)
        spans = [Span(" ", ground="bg"), Span(shown, ground="bg", bold=True)]
        if on:
            spans.append(Span("▏", "accent", "bg"))
        elif not typed:
            spans.append(Span(cut(hint, columns - 4), "quiet", "bg"))
        line = fill(spans, columns, "bg")
        return [item._replace(key=f"field:{name}", on=start) for item in line]

    def _heard(self, found: dict[str, Any]) -> None:
        self._bottom = self._bottom or len(found["messages"]) != len(self.chat["messages"])
        self.chat = found
