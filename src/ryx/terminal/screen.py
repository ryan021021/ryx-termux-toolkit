"""A tela cheia do terminal (`ryx panel --terminal`): navegar, tocar, agir e conversar.

É o mesmo painel da página, com o mesmo `Service`: ação que grava simula primeiro, mostra a
simulação e só então pede o segundo toque. Leitura e ação rodam fora da thread que desenha, e o
resultado entra pela fila `_ready`, em `tick`.
"""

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
from ryx.dashboard.panel_actions import ACTIONS
from ryx.dashboard.panel_data import KNOWN_ERRORS, PULSES, Service, clean, clean_text
from ryx.terminal import screen_hub as hub
from ryx.terminal import screen_more as more
from ryx.terminal import screen_views as views
from ryx.terminal.term import Event, Line, Span, cut, fill, width

REFRESH_S, PULSE_S, WATCH_S, NOTICE_S = 30.0, 4.0, 0.5, 7.0
UPDATES_S = 1800.0  # o apt demora no celular
WIDE, SIDE = 100, 20
MIN_COLUMNS, MIN_ROWS = 28, 10
MAX_TYPED = 4000
DIGITS = "1234567890"  # as dez primeiras seções

Draw = Callable[["Screen", int, int], list[Line]]
TABS: tuple[tuple[str, Draw], ...] = (
    ("Início", views.home),
    ("Serviços", views.services),
    ("Sempre ligado", more.always),
    ("Projetos", more.projects),
    ("Arquivos", more.files),
    ("Processos", views.processes),
    ("Loja", hub.shop),
    ("Contas", more.accounts),
    ("Agentes", hub.crew),
    ("Bots", hub.bots),
    ("Conversa", views.talk),
    ("Aparelhos", views.mesh),
    ("Tarefas", views.tasks),
    ("Checagens", views.system),
    ("Registro", views.log),
    ("Ações", views.actions),
)
GROUPS = (  # nome e quantas seções, na ordem de `TABS`; os mesmos da página
    ("Início", 1),
    ("Servidor", 5),
    ("Loja", 1),
    ("IA", 4),
    ("Rede", 2),
    ("Sistema", 3),
)
NAMES = tuple(name for name, _draw in TABS)
TALK, FIND, LOG = (NAMES.index(name) for name in ("Conversa", "Ações", "Registro"))
HUB = {  # seção e onde a leitura fica
    "Loja": "shop",
    "Contas": "accounts",
    "Agentes": "crew",
    "Bots": "bots",
    "Projetos": "projects",
    "Arquivos": "files",
}
ORDER = {
    "start": "Ligar",
    "stop": "Parar",
    "restart": "Religar",
    "enable": "Ligar sozinho:",
    "disable": "Não ligar mais sozinho:",
}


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


def _spare(item: Mapping[str, Any]) -> bool:
    """Opcional que pode ficar guardado. O pedido do agente e o que já vem marcado aparecem."""
    return bool(item["optional"] and not item["start"] and not item["long"])


def _even(spans: list[Span], columns: int) -> list[Line]:
    """Botões do mesmo tamanho, em quantas fileiras precisar."""
    longest = max(width(item.text) for item in spans)
    across = max(1, min(len(spans), columns // longest))
    cell = columns // across
    rows = []
    for start in range(0, len(spans), across):
        line = []
        for item in spans[start : start + across]:
            space = max(0, cell - width(item.text))
            wide = " " * (space // 2) + item.text + " " * (space - space // 2)
            line.append(item._replace(text=wide))
        rows.append(fill(line, columns, "surface"))
    return rows


@dataclass
class Screen:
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
                ready.error = str(clean(str(exc)))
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

    # ---- arquivos ------------------------------------------------------------------------------

    def open_folder(self, shelf: str, path: str) -> None:
        if (shelf, path) != self.where:
            self.hub.pop("folder", None)
        self.where = (shelf, path)

        def then(found: dict[str, Any]) -> None:
            if (shelf, path) == self.where:  # a resposta de uma pasta que já ficou para trás
                self.hub["folder"] = {"status": "ok", **found}

        def fail(error: str) -> None:
            if (shelf, path) == self.where:
                self.hub["folder"] = {"status": "error", "detail": error}

        def read() -> dict[str, Any]:
            return self.service.files_list(shelf, path)

        self.call(f"folder {shelf}/{path}", read, then, fail)

    def open_file(self, shelf: str, path: str) -> None:
        self.hub.pop("file", None)
        self.open(path, lambda columns: more.file_sheet(self, shelf, path, columns))

        def read() -> dict[str, Any]:
            return {"text": clean_text(self.service.files_read(shelf, path)["text"])}

        self._read("file", read)

    def trash_file(self, shelf: str, path: str) -> None:
        def then(_found: object) -> None:
            self.back()
            self.say("Foi para a lixeira. Dá para devolver.")
            self._load_hub()

        self.call("trash", lambda: self.service.files_trash(shelf, path), then)

    def restore_file(self, shelf: str, ident: str) -> None:
        def then(_found: object) -> None:
            self.say("Devolvido.")
            self._load_hub()

        self.call("restore", lambda: self.service.files_restore(shelf, ident), then)

    def search_shop(self) -> None:
        asked = self.texts.get("shop", "").strip()
        self.typing = ""

        def then(found: dict[str, Any]) -> None:
            self.hub["packages"] = {"status": "ok", "asked": asked, **found}

        def fail(error: str) -> None:
            self.hub["packages"] = {"status": "error", "asked": asked, "detail": error}

        self.call("packages", lambda: self.service.store_search(asked), then, fail)

    def _arrived(self, found: dict[str, Any]) -> None:
        self.state = found
        if not self.chosen:
            chosen = [x["name"] for x in found["ai"].get("adapters", []) if x["chosen"]]
            self.chosen = chosen[0] if chosen else ""

    def _beat(self, found: dict[str, Any]) -> None:
        self.pulse = found
        percent = views.used(found["memory_free_mb"], found["memory_total_mb"])
        self.pulses.append({"at": found["at"], "memory": percent, "cpu": found["cpu_percent"]})

    def _load_catalog(self) -> None:
        def then(found: dict[str, Any]) -> None:
            self.catalog = found["items"]

        self.call("catalog", self.service.actions, then)

    def _load_jobs(self) -> None:
        def then(found: dict[str, Any]) -> None:
            self.jobs = found["items"]

        self.call("jobs", self.service.job_list, then)

    # ---- o que as seções usam ------------------------------------------------------------------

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
        return views.button(key, label, lambda: self.open_action(action, given), tone)

    def tick_box(self, name: str, label: str) -> Span:
        on = self.ticks.get(name, False)

        def flip() -> None:
            self.ticks[name] = not on

        mark = "[x]" if on else "[ ]"
        return views.button(f"tick:{name}", f"{mark} {label}", flip, "accent" if on else "text")

    def field(self, name: str, hint: str, columns: int) -> Line:
        """Campo de uma linha. Com o cursor, mostra o fim do que foi digitado."""
        typed, on = self.texts.get(name, ""), self.typing == name

        def start() -> None:
            self.typing = name

        shown = views.short(typed, columns - 4)
        spans = [Span(" ", ground="bg"), Span(shown, ground="bg", bold=True)]
        if on:
            spans.append(Span("▏", "accent", "bg"))
        elif not typed:
            spans.append(Span(cut(hint, columns - 4), "quiet", "bg"))
        line = fill(spans, columns, "bg")
        return [item._replace(key=f"field:{name}", on=start) for item in line]

    # ---- folhas e ações ------------------------------------------------------------------------

    def open(self, name: str, draw: Callable[[int], list[Line]]) -> None:
        self.typing = ""
        self.sheets.append(Sheet(name, draw))
        self._scroll[f"sheet:{name}"] = 0
        self._focus, self._follow = "", True

    def back(self) -> None:
        if self.sheets:
            self.sheets.pop()
        self.typing, self._focus, self._follow = "", "", True

    def go(self, tab: int) -> None:
        self.tab, self.sheets, self.typing = tab, [], ""
        self._focus, self._follow = "", False
        if tab == LOG:
            self._load_log()
        if tab == FIND:
            self._load_catalog()
            self._load_jobs()
        if tab == TALK:
            self._bottom = True
        self._load_hub()

    def doors(self, columns: int) -> list[Line]:
        return hub.doors(self, columns, lambda name: self.go(NAMES.index(name)))

    def open_service(self, name: str) -> None:
        self.open(name, lambda columns: views.service_sheet(self, name, columns))

    def open_task(self, task_id: str) -> None:
        self.open(task_id, lambda columns: views.task_sheet(self, task_id, columns))

    def open_peer(self, peer_id: str) -> None:
        self.open(peer_id, lambda columns: views.peer_sheet(self, peer_id, columns))

    def open_log(self, name: str) -> None:
        self.source, self.log_lines = name, None
        if self.tab == LOG and not self.sheets:
            self._load_log()
        else:
            self.go(LOG)

    def _load_log(self) -> None:
        name = self.source

        def read() -> dict[str, Any]:
            return self.service.service_log(name) if name else self.service.snapshot()["log"]

        def then(found: dict[str, Any]) -> None:
            if name == self.source:
                self.log_lines = found

        def fail(error: str) -> None:
            then({"status": "error", "detail": error})

        self.call(f"log {name}", read, then, fail)

    def open_action(self, action: str, given: dict[str, str] | None = None) -> None:
        known = ACTIONS[action]
        found = [item for item in self.catalog or [] if item["id"] == action]
        if known.listed and not found:
            wait = "a lista de ações ainda está carregando" if self.catalog is None else (
                f"o módulo {known.module} está desligado em modules.toml"
            )  # fmt: skip
            self.say(f"Não dá agora: {wait}.", bad=True)
            return
        plain = {"id": action, "title": known.title, "about": known.about, "writes": known.writes,
                 "danger": known.danger, "fields": []}  # fmt: skip
        act = Act(found[0] if found else plain, dict(given or {}))
        self._acts = [*self._running(), act]
        ready = all(item["name"] in act.given for item in act.item["fields"])
        for item in act.item["fields"]:
            self.texts[f"form:{item['name']}"] = act.given.get(item["name"], item["start"])
            if item["options"] and item["start"]:
                act.given.setdefault(item["name"], item["start"])
        self.open(act.item["title"], lambda columns: self._act_sheet(act, columns))
        if ready:
            self._launch(act)
        else:
            self._loose(act)  # falta escolher algo: o que já veio escrito ainda pode mudar

    def open_job(self, job_id: str) -> None:
        def then(job: dict[str, Any]) -> None:
            known = ACTIONS[job["action"]]
            item = {"title": known.title, "about": known.about, "writes": known.writes,
                    "danger": known.danger, "fields": []}  # fmt: skip
            act = Act(item, {}, job, mine=False)
            self._acts = [*self._running(), act]
            self.open(known.title, lambda columns: self._act_sheet(act, columns))

        self.call(f"job {job_id}", lambda: self.service.job(job_id), then)

    def _launch(self, act: Act, plan: str | None = None) -> None:
        for item in act.item["fields"]:
            if item["options"] is None and item["name"] not in act.given:
                act.given[item["name"]] = self.texts[f"form:{item['name']}"].strip()
        act.error, self.typing = "", ""

        def then(job: dict[str, Any]) -> None:
            act.job = job
            self._focus = ""
            self._load_jobs()

        def fail(error: str) -> None:
            act.error = error
            self._loose(act)

        action, given = str(act.item["id"]), dict(act.given)
        self.call("run", lambda: self.service.run_action(action, given, plan), then, fail)

    def _watch(self, act: Act) -> Callable[[dict[str, Any]], None]:
        def then(job: dict[str, Any]) -> None:
            act.job = job
            if job["state"] == "RUNNING":
                return
            self._focus = ""
            self._load_jobs()
            if job["mode"] == "apply":
                word = views.JOB[job["state"]][2].lower()
                self.say(f"{job['title']}: {word}.", bad=job["state"] == "FAILED")
                self.refresh()
                self._load_catalog()

        return then

    def _stop(self, act: Act) -> None:
        assert act.job is not None  # noqa: S101 — o botão só existe com a ação rodando
        job_id = act.job["id"]

        def work() -> dict[str, Any]:
            self.service.jobs.stop(job_id)
            return self.service.job(job_id)

        self.call("stop", work, self._watch(act))

    def _act_sheet(self, act: Act, columns: int) -> list[Line]:
        inner = views.inside(columns)
        body = [*views.text(act.item["about"], inner, "quiet"), []]
        if act.job is None:
            body += self._form(act, inner)
            return views.card(act.item["title"], body, columns)
        job = act.job
        if act.planned:
            body += views.text("Nada foi feito ainda. É isto que vai acontecer:", inner, bold=True)
        else:
            mode = "simulação, " if job["mode"] == "simulate" else ""
            extra = f" ({mode}{views.span(job['seconds'])})"
            body.append(views.look(views.JOB[job["state"]], extra))
        buttons = []
        if act.planned:
            tone = "bad" if act.item["danger"] else "accent"
            buttons = [
                views.button("stay", "Voltar", self.back),
                views.button("yes", "Fazer agora", lambda: self._launch(act, job["plan"]), tone),
            ]
        if job["state"] == "RUNNING":
            buttons.insert(0, views.button("stop", "Parar", lambda: self._stop(act), "bad"))
        failed = act.mine and job["mode"] == "simulate" and job["state"] == "FAILED"
        if failed and act.item["fields"]:
            buttons = [views.button("again", "Mudar a resposta", lambda: self._again(act))]
        body += [[], *views.flow(buttons, inner), []] if buttons else [[]]
        if act.error:
            body += [*views.text(act.error, inner, "bad"), []]
        for line in job["lines"] or (["…"] if job["state"] == "RUNNING" else ["Sem saída."]):
            body += [
                fill([Span(" "), Span(part, ground="bg")], inner, "bg")
                for part in views.wrap(line, inner - 2)
            ]
        tail = "" if job["mode"] == "read" else " --apply --yes"
        body += [[], *views.text(f"O mesmo que: {job['command']}{tail}", inner, "quiet")]
        return views.card(act.item["title"], body, columns)

    @staticmethod
    def _loose(act: Act) -> None:
        """Campo digitado volta a valer pelo que está escrito na tela."""
        for item in act.item["fields"]:
            if item["options"] is None:
                act.given.pop(item["name"], None)

    def _again(self, act: Act) -> None:
        """A simulação recusou: volta ao formulário com o que já estava preenchido."""
        self._loose(act)
        act.job, act.error, self._focus = None, "", ""

    def _form(self, act: Act, inner: int) -> list[Line]:
        body: list[Line] = []
        empty, hidden = False, 0
        for item in act.item["fields"]:
            name, options = item["name"], item["options"]
            if _spare(item) and not act.more and not act.given.get(name):
                hidden += 1
                continue
            body.append([Span(item["label"], bold=True)])
            if item["optional"]:
                body.append([Span("se quiser", "quiet")])
            if options is None:
                body += [self.field(f"form:{name}", "", inner), []]
                continue
            if not options:
                empty = empty or not item["optional"]
                body += [*views.text("Nada para escolher ainda.", inner, "quiet"), []]
            for option in options:
                on = act.given.get(name) == option["value"]

                def pick(name: str = name, value: str = option["value"], free: bool = on) -> None:
                    act.given[name] = value
                    if free and act.item_optional(name):  # tocar de novo tira a escolha
                        del act.given[name]

                row = [Span("● " if on else "○ ", "accent"), Span(option["text"], bold=on)]
                body.append(views.press(row, inner, f"pick:{name}:{option['value']}", pick))
            body.append([])
        if act.error:
            body += [*views.text(act.error, inner, "bad"), []]
        if "run" in self._waiting:
            return [*body, *views.text("Um instante…", inner, "quiet")]
        if empty:
            return body
        label = "Simular" if act.item["writes"] else "Rodar"
        buttons = [views.button("run", label, lambda: self._try(act), "accent")]
        if hidden:

            def show() -> None:
                act.more = True

            buttons.append(views.button("more", f"Mais opções ({hidden})", show))
        return [*body, *views.flow(buttons, inner)]

    def _try(self, act: Act) -> None:
        for item in act.item["fields"]:
            missing = item["name"] not in act.given and not item["optional"]
            if item["options"] is not None and missing:
                act.error = f"Escolha: {item['label'].lower()}."
                return
        self._launch(act)

    def _ask(
        self,
        title: str,
        ask: Callable[[str | None], dict[str, Any]],
        after: Callable[[], None],
    ) -> None:
        """Simula, mostra e só faz com o plano da simulação: o contrato de `service_action`."""

        def show(found: dict[str, Any]) -> None:
            def done(result: dict[str, Any]) -> None:
                self.back()
                after()
                self.say(" ".join(result["lines"][-1:]) or f"{title}: feito.")
                self.refresh()

            def fail(error: str) -> None:
                self.back()
                self._complain(error)
                self.refresh()

            def sure() -> None:
                self.call("order", lambda: ask(found["plan"]), done, fail)

            def draw(columns: int) -> list[Line]:
                inner = views.inside(columns)
                said = "Nada foi feito ainda. É isto que vai acontecer:"
                body = views.text(said, inner, bold=True)
                for line in found["lines"]:
                    body += views.text(line, inner, "quiet")
                body.append([])
                if "order" in self._waiting:
                    body += views.text("Um instante…", inner, "quiet")
                else:
                    go = views.button("yes", "Fazer agora", sure, "bad")
                    stay = views.button("stay", "Voltar", self.back)
                    body += views.flow([stay, go], inner)
                return views.card(title, body, columns)

            self.open(title, draw)

        self.call("order", lambda: ask(None), show)

    def order(self, name: str, action: str) -> None:
        def ask(plan: str | None) -> dict[str, Any]:
            return self.service.service_action(name, action, plan)

        self._ask(f"{ORDER[action]} {name}", ask, lambda: None)

    def cancel(self, task_id: str) -> None:
        def ask(plan: str | None) -> dict[str, Any]:
            return self.service.cancel(task_id, plan)

        self._ask(f"Cancelar a tarefa {task_id}", ask, lambda: None)

    # ---- conversa ------------------------------------------------------------------------------

    def _heard(self, found: dict[str, Any]) -> None:
        self._bottom = self._bottom or len(found["messages"]) != len(self.chat["messages"])
        self.chat = found

    def send(self) -> None:
        text, chosen = self.texts.get("chat", "").strip(), self.adapter()
        if not text or self.chat["busy"]:
            return
        if chosen is None or chosen["state"] in views.CANNOT_TALK:
            self.say("Esse modelo ainda não está pronto: escolha outro.", bad=True)
            return
        share = self.ticks.get("share", False) and bool(chosen["external"])
        heavy = self.ticks.get("heavy", False) and not chosen["external"]
        name = self.chosen

        def then(found: dict[str, Any]) -> None:
            self.texts["chat"] = ""
            self._heard(found)

        self.call("send", lambda: self.service.ask(name, text, share, heavy), then)

    def clear_chat(self) -> None:
        def work() -> dict[str, Any]:
            self.service.chat.clear()
            return self.service.conversation()

        self.call("clear", work, self._heard)

    # ---- teclas e toque ------------------------------------------------------------------------

    def handle(self, event: Event) -> None:
        if event.kind == "tap":
            for row, left, right, on, key in self._spots:
                if event.row == row and left <= event.column < right:
                    self.typing, self._focus, self._follow = "", key, False
                    on()
                    return
        elif event.kind == "wheel":
            self._move_page(-3 if event.value == "up" else 3)
        elif event.kind == "text":
            self._typed(event.value)
        elif event.value == "quit":
            self.done = True
        elif self.typing:
            self._edit(event.value)
        else:
            self._key(event.value)

    def _typed(self, text: str) -> None:
        if self.typing:
            self.texts[self.typing] = (self.texts.get(self.typing, "") + text)[:MAX_TYPED]
            return
        for char in text[:1]:  # texto colado sem campo aberto não vira uma fileira de atalhos
            if char in DIGITS:
                self.go(DIGITS.index(char))
            elif char == " ":
                self._key("enter")
            elif char in "qQ":
                self._leave()
            elif char in "rR":
                self.refresh()
                self.say("Medindo de novo.")
            elif char == "/":
                self.go(FIND)
                self.typing = "find"

    def _leave(self) -> None:
        writing = [act for act in self._running() if act.job and act.job["mode"] != "read"]
        if writing and not self._warned:
            self._warned = True
            self.say("Tem ação rodando. Aperte q de novo para parar tudo e sair.", bad=True)
            return
        self.done = True

    def _edit(self, name: str) -> None:
        if name == "backspace":
            self.texts[self.typing] = self.texts.get(self.typing, "")[:-1]
        elif name == "clear":
            self.texts[self.typing] = ""
        elif name == "enter" and self.typing == "chat":
            self.send()
        elif name == "enter" and self.typing == "shop":
            self.search_shop()
        elif name in ("enter", "escape", "tab", "backtab", "up", "down"):
            self.typing = ""
            if name in ("up", "down"):
                self._key(name)
        elif name in ("pageup", "pagedown"):
            self._key(name)

    def _key(self, name: str) -> None:
        if name in ("tab", "backtab"):
            self.go((self.tab + (1 if name == "tab" else -1)) % len(TABS))
        elif name == "escape" or (name == "backspace" and self.sheets):
            self.back()
        elif name == "enter":
            on = self._press.get(self._focus)
            if on:
                on()
        elif name in ("up", "down", "left", "right"):
            self._move(name)
        elif name in ("pageup", "pagedown"):
            self._move_page(-self._page if name == "pageup" else self._page)
        elif name in ("home", "end"):
            self._move_page(-100_000 if name == "home" else 100_000)

    def _view(self) -> str:
        return f"sheet:{self.sheets[-1].name}" if self.sheets else f"tab:{self.tab}"

    def _move_page(self, rows: int) -> None:
        self._follow = False
        self._scroll[self._view()] = max(0, self._scroll.get(self._view(), 0) + rows)

    def _move(self, name: str) -> None:
        at = next((n for n, item in enumerate(self._order) if item[0] == self._focus), None)
        if at is None:
            self._move_page(-1 if name == "up" else 1)
            return
        _key, row, column = self._order[at]
        if name in ("left", "right"):
            near = self._order[
                max(0, min(len(self._order) - 1, at + (1 if name == "right" else -1)))
            ]
            self._focus, self._follow = near[0], True
            return
        rows = [
            item[1] for item in self._order if (item[1] < row if name == "up" else item[1] > row)
        ]
        if not rows:  # não há mais o que escolher: mostra o resto da página
            self._move_page(-100_000 if name == "up" else 1)
            return
        target = max(rows) if name == "up" else min(rows)
        same = [item for item in self._order if item[1] == target]
        self._focus = min(same, key=lambda item: abs(item[2] - column))[0]
        self._follow = True

    # ---- pintura -------------------------------------------------------------------------------

    def _header(self, columns: int) -> Line:
        left: Line = [Span(" ")]
        if columns < WIDE - SIDE:
            left += [Span("KRAKEN MESH", "accent", bold=True), Span("  ")]
        if self.state:
            tone, sign, title = views.server_title(self.state["server"])
            left += [Span(f"{sign} ", tone, bold=True), Span(title)]
        right: Line = []
        battery = self.state.get("node", {}).get("battery_percent")
        if self._running():
            right.append(Span("▸ rodando  ", "info"))
        if battery is not None:
            right.append(Span(f"{battery}%  ", "warn" if battery < 20 else "quiet"))
        right.append(Span(f"{self.now().astimezone():%H:%M} ", "quiet"))
        return fill(views.ends(left, right, columns), columns, "surface")

    def _hint(self, columns: int) -> Line:
        said, bad, until = self._notice
        if said and self.clock() < until:
            tone = "bad" if bad else "info"
            return fill([Span(f" {said}", "bg", tone, True)], columns, tone)
        if self.typing:
            verb = {"chat": "envia", "shop": "procura"}.get(self.typing, "confirma")
            said = f" Enter {verb} · Esc fecha o campo"
            if self.local_touch:
                said = f" Toque aqui abre o teclado · Enter {verb} · Esc solta o toque"
        elif self.sheets:
            said = " Setas escolhem · Enter abre · Esc volta"
        elif columns < 60:
            said = " Toque ou setas+Enter · / busca · q sai"
        else:
            said = " Toque ou setas+Enter · 1 a 0: seções · / busca · r mede de novo · q sai"
        return fill([Span(said, "quiet")], columns, "bg")

    def _tab_span(self, at: int, label: str) -> Span:
        on = at == self.tab
        ink, ground = ("text", "field") if on else ("quiet", "surface")
        return Span(label, ink, ground, on, f"tab:{at}", lambda: self.go(at))

    def _tab_rows(self, columns: int) -> list[Line]:
        """No celular o menu fica embaixo: os grupos e, em cima deles, as seções do aberto."""
        rows, start = [], 0
        spans = []
        for name, count in GROUPS:
            on = start <= self.tab < start + count
            ink, ground = ("bg", "accent") if on else ("quiet", "surface")
            go = self.tab if on else start
            spans.append(Span(name, ink, ground, on, f"group:{name}", lambda at=go: self.go(at)))
            if on and count > 1:
                inside = [self._tab_span(at, NAMES[at]) for at in range(start, start + count)]
                rows += _even(inside, columns)
            start += count
        return [*rows, *_even(spans, columns)]

    def _sidebar(self, rows: int) -> list[Line]:
        lines: list[Line] = [
            fill([Span(" ")], SIDE, "surface"),
            fill([Span(" KRAKEN MESH", "accent", bold=True)], SIDE, "surface"),
            fill([Span(" ")], SIDE, "surface"),
        ]
        for at, (name, _draw) in enumerate(TABS):
            mark = Span("▌" if at == self.tab else " ", "accent")
            line = fill(
                [mark, self._tab_span(at, f"{DIGITS[at : at + 1] or ' '} {name}".ljust(SIDE - 1))],
                SIDE,
                "surface",
            )
            lines.append(line)
        lines += [fill([Span(" ")], SIDE, "surface") for _ in range(max(0, rows - len(lines)))]
        return lines[:rows]

    def _dock(self, columns: int) -> list[Line]:
        """A caixa de escrever fica sempre à vista na conversa."""
        if self.tab != TALK or self.sheets:
            return []
        send = views.button("chat:send", "Enviar", self.send, "accent")
        box = self.field("chat", "Escreva aqui", columns - width(send.text) - 3)
        edge = fill([Span("▔" * columns, "limb")], columns, "surface")
        return [edge, fill([Span(" "), *box, Span(" "), send], columns, "surface")]

    def _body(self, columns: int, rows: int) -> list[Line]:
        if self.sheets:
            up = fill([Span(" ‹ Voltar", "info", bold=True)], columns, "bg")
            top = [span._replace(key="back", on=self.back) for span in up]
            return [top, views.blank(columns), *self.sheets[-1].draw(columns)]
        if not self.state:
            return [views.blank(columns), fill([Span(" Medindo este aparelho…")], columns, "bg")]
        if self.tab == 0:
            return views.home(self, columns, rows)
        return [views.blank(columns), *TABS[self.tab][1](self, columns, rows)]

    def paint(self, columns: int, rows: int) -> list[Line]:
        self._spots = []
        if columns < MIN_COLUMNS or rows < MIN_ROWS:
            said = fill([Span("Aumente a tela.")], max(1, columns), "bg")
            return [said, *(views.blank(max(1, columns)) for _ in range(rows - 1))]
        side = SIDE if columns >= WIDE else 0
        inner = columns - side
        dock = self._dock(inner)
        foot = [*dock, self._hint(inner), *([] if side else self._tab_rows(columns))]
        room = rows - 1 - len(foot)
        body = self._body(inner, room)
        self._arrange(body, dock)
        scroll = self._window(len(body), room)
        shown = body[scroll : scroll + room]
        shown += [views.blank(inner) for _ in range(room - len(shown))]
        frame = [self._header(inner), *shown, *foot]
        if side:
            bar = self._sidebar(rows)
            frame = [[*left, *right] for left, right in zip(bar, frame, strict=True)]
        return [self._mark(at, line) for at, line in enumerate(frame)]

    def _arrange(self, body: list[Line], dock: list[Line]) -> None:
        """Ordem do que dá para escolher. Se o escolhido sumiu, fica no vizinho."""
        before = next((n for n, item in enumerate(self._order) if item[0] == self._focus), 0)
        self._order, self._press = [], {}
        for row, line in enumerate([*body, *dock]):
            column = 0
            for span in line:
                if span.on and span.key not in self._press:
                    self._order.append((span.key, row, column))
                    self._press[span.key] = span.on
                column += width(span.text)
        if self._focus in self._press or not self._order:
            return
        if self._focus:
            self._focus = self._order[min(before, len(self._order) - 1)][0]
        elif "yes" in self._press:  # um Enter a mais nunca confirma uma gravação
            self._focus = "stay"
        else:
            keys = [item[0] for item in self._order]
            self._focus = keys[1] if keys[0] == "back" and len(keys) > 1 else keys[0]

    def _window(self, total: int, room: int) -> int:
        view = self._view()
        last = max(0, total - room)
        scroll = min(self._scroll.get(view, 0), last)
        if self._bottom:
            scroll, self._bottom = last, False
        elif self._follow:
            row = next((item[1] for item in self._order if item[0] == self._focus), 0)
            if row < total:
                scroll = max(min(scroll, row - 1), row - room + 2, 0)
            if self._order and self._focus == self._order[0][0]:
                scroll = 0 if row < room else scroll
            scroll = min(scroll, last)
        self._scroll[view], self._page = scroll, max(1, room - 2)
        return scroll

    def _mark(self, row: int, line: Line) -> Line:
        """Acende o escolhido e anota onde cada botão caiu, para o toque."""
        done, column = [], 0
        for span in line:
            size = width(span.text)
            if span.on:
                self._spots.append((row, column, column + size, span.on, span.key))
                if span.key == self._focus and not self.typing:
                    span = span._replace(ink="bg", ground="accent")
            done.append(span)
            column += size
        return done
