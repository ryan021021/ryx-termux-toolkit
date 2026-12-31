"""A pintura: cabeçalho, barra das seções, corpo e janela."""

from __future__ import annotations

from ryx.terminal import screen_bits as bits
from ryx.terminal import screen_home
from ryx.terminal.screen_core import Core
from ryx.terminal.screen_keys import DIGITS
from ryx.terminal.screen_map import GROUPS, NAMES, TABS, TALK
from ryx.terminal.term import Line, Span, fill, width

WIDE, SIDE = 100, 20
MIN_COLUMNS, MIN_ROWS = 28, 10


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


class Paint(Core):
    def _header(self, columns: int) -> Line:
        left: Line = [Span(" ")]
        if columns < WIDE - SIDE:
            left += [Span("KRAKEN MESH", "accent", bold=True), Span("  ")]
        if self.state:
            tone, sign, title = screen_home.server_title(self.state["server"])
            left += [Span(f"{sign} ", tone, bold=True), Span(title)]
        right: Line = []
        battery = self.state.get("node", {}).get("battery_percent")
        if self._running():
            right.append(Span("▸ rodando  ", "info"))
        if battery is not None:
            right.append(Span(f"{battery}%  ", "warn" if battery < 20 else "quiet"))
        right.append(Span(f"{self.now().astimezone():%H:%M} ", "quiet"))
        return fill(bits.ends(left, right, columns), columns, "surface")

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
        send = bits.button("chat:send", "Enviar", self.send, "accent")
        box = self.field("chat", "Escreva aqui", columns - width(send.text) - 3)
        edge = fill([Span("▔" * columns, "limb")], columns, "surface")
        return [edge, fill([Span(" "), *box, Span(" "), send], columns, "surface")]

    def _body(self, columns: int, rows: int) -> list[Line]:
        if self.sheets:
            up = fill([Span(" ‹ Voltar", "info", bold=True)], columns, "bg")
            top = [span._replace(key="back", on=self.back) for span in up]
            return [top, bits.blank(columns), *self.sheets[-1].draw(columns)]
        if not self.state:
            return [bits.blank(columns), fill([Span(" Medindo este aparelho…")], columns, "bg")]
        if self.tab == 0:
            return screen_home.home(self, columns, rows)
        return [bits.blank(columns), *TABS[self.tab][1](self, columns, rows)]

    def paint(self, columns: int, rows: int) -> list[Line]:
        self._spots = []
        if columns < MIN_COLUMNS or rows < MIN_ROWS:
            said = fill([Span("Aumente a tela.")], max(1, columns), "bg")
            return [said, *(bits.blank(max(1, columns)) for _ in range(rows - 1))]
        side = SIDE if columns >= WIDE else 0
        inner = columns - side
        dock = self._dock(inner)
        foot = [*dock, self._hint(inner), *([] if side else self._tab_rows(columns))]
        room = rows - 1 - len(foot)
        body = self._body(inner, room)
        self._arrange(body, dock)
        scroll = self._window(len(body), room)
        shown = body[scroll : scroll + room]
        shown += [bits.blank(inner) for _ in range(room - len(shown))]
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
