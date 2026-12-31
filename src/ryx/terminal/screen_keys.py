"""As teclas e o toque."""

from __future__ import annotations

from typing import Any

from ryx.terminal import screen_views as views
from ryx.terminal.screen_core import Core
from ryx.terminal.screen_map import FIND, TABS
from ryx.terminal.term import Event

MAX_TYPED = 4000
DIGITS = "1234567890"  # as dez primeiras seções


class Keys(Core):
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
