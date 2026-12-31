"""As folhas que abrem por cima da seção: serviço, tarefa, aparelho, registro e ação."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from ryx.dashboard.service.actions import ACTIONS
from ryx.terminal import screen_bits as bits
from ryx.terminal import screen_details
from ryx.terminal import screen_hub as hub
from ryx.terminal import screen_views as views
from ryx.terminal.screen_bits import JOB
from ryx.terminal.screen_core import Act, Core, Sheet
from ryx.terminal.screen_map import FIND, LOG, NAMES, ORDER, TALK
from ryx.terminal.term import Line, Span, fill


def _spare(item: Mapping[str, Any]) -> bool:
    """Opcional que pode ficar guardado. O pedido do agente e o que já vem marcado aparecem."""
    return bool(item["optional"] and not item["start"] and not item["long"])


class Sheets(Core):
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
        self.open(name, lambda columns: screen_details.service_sheet(self, name, columns))

    def open_task(self, task_id: str) -> None:
        self.open(task_id, lambda columns: screen_details.task_sheet(self, task_id, columns))

    def open_peer(self, peer_id: str) -> None:
        self.open(peer_id, lambda columns: screen_details.peer_sheet(self, peer_id, columns))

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
                word = JOB[job["state"]][2].lower()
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
        inner = bits.inside(columns)
        body = [*bits.text(act.item["about"], inner, "quiet"), []]
        if act.job is None:
            body += self._form(act, inner)
            return bits.card(act.item["title"], body, columns)
        job = act.job
        if act.planned:
            body += bits.text("Nada foi feito ainda. É isto que vai acontecer:", inner, bold=True)
        else:
            mode = "simulação, " if job["mode"] == "simulate" else ""
            extra = f" ({mode}{bits.span(job['seconds'])})"
            body.append(bits.look(JOB[job["state"]], extra))
        buttons = []
        if act.planned:
            tone = "bad" if act.item["danger"] else "accent"
            buttons = [
                bits.button("stay", "Voltar", self.back),
                bits.button("yes", "Fazer agora", lambda: self._launch(act, job["plan"]), tone),
            ]
        if job["state"] == "RUNNING":
            buttons.insert(0, bits.button("stop", "Parar", lambda: self._stop(act), "bad"))
        failed = act.mine and job["mode"] == "simulate" and job["state"] == "FAILED"
        if failed and act.item["fields"]:
            buttons = [bits.button("again", "Mudar a resposta", lambda: self._again(act))]
        body += [[], *bits.flow(buttons, inner), []] if buttons else [[]]
        if act.error:
            body += [*bits.text(act.error, inner, "bad"), []]
        for line in job["lines"] or (["…"] if job["state"] == "RUNNING" else ["Sem saída."]):
            body += [
                fill([Span(" "), Span(part, ground="bg")], inner, "bg")
                for part in views.wrap(line, inner - 2)
            ]
        tail = "" if job["mode"] == "read" else " --apply --yes"
        body += [[], *bits.text(f"O mesmo que: {job['command']}{tail}", inner, "quiet")]
        return bits.card(act.item["title"], body, columns)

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
                body += [*bits.text("Nada para escolher ainda.", inner, "quiet"), []]
            for option in options:
                on = act.given.get(name) == option["value"]

                def pick(name: str = name, value: str = option["value"], free: bool = on) -> None:
                    act.given[name] = value
                    if free and act.item_optional(name):  # tocar de novo tira a escolha
                        del act.given[name]

                row = [Span("● " if on else "○ ", "accent"), Span(option["text"], bold=on)]
                body.append(bits.press(row, inner, f"pick:{name}:{option['value']}", pick))
            body.append([])
        if act.error:
            body += [*bits.text(act.error, inner, "bad"), []]
        if "run" in self._waiting:
            return [*body, *bits.text("Um instante…", inner, "quiet")]
        if empty:
            return body
        label = "Simular" if act.item["writes"] else "Rodar"
        buttons = [bits.button("run", label, lambda: self._try(act), "accent")]
        if hidden:

            def show() -> None:
                act.more = True

            buttons.append(bits.button("more", f"Mais opções ({hidden})", show))
        return [*body, *bits.flow(buttons, inner)]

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
                inner = bits.inside(columns)
                said = "Nada foi feito ainda. É isto que vai acontecer:"
                body = bits.text(said, inner, bold=True)
                for line in found["lines"]:
                    body += bits.text(line, inner, "quiet")
                body.append([])
                if "order" in self._waiting:
                    body += bits.text("Um instante…", inner, "quiet")
                else:
                    go = bits.button("yes", "Fazer agora", sure, "bad")
                    stay = bits.button("stay", "Voltar", self.back)
                    body += bits.flow([stay, go], inner)
                return bits.card(title, body, columns)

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
