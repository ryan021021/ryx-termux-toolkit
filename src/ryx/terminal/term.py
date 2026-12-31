"""Terminal em tela cheia: cor, tecla, toque e o laço que redesenha. O que aparece é com `screen`.

Só biblioteca padrão e nada de curses: o Termux e qualquer SSH entendem estas sequências. O
desenho é uma lista de linhas com largura exata, então dá para testar sem terminal nenhum.
"""

from __future__ import annotations

import os
import re
import select
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from typing import NamedTuple, Protocol, TextIO

from ryx.core.outcome import UserError

# A paleta aprovada, a mesma de assets/tokens.json (um teste compara).
PALETTE = {
    "obsidian": "#080d0b",
    "abyss": "#164d42",
    "emerald": "#087f5b",
    "acid": "#9cff45",
    "cyan": "#52d9d2",
    "ice": "#e8f0e9",
    "amber": "#ffb454",
    "critical": "#ff5c68",
}
Color = tuple[int, int, int]


def _rgb(name: str) -> Color:
    raw = PALETTE[name]
    return int(raw[1:3], 16), int(raw[3:5], 16), int(raw[5:7], 16)


def _mix(name: str, percent: int, base: str) -> Color:
    one, two = _rgb(name), _rgb(base)
    red, green, blue = (
        round(a * percent / 100 + b * (100 - percent) / 100) for a, b in zip(one, two, strict=True)
    )
    return red, green, blue


COLORS: dict[str, Color] = {
    "bg": _rgb("obsidian"),
    "surface": _mix("abyss", 20, "obsidian"),
    "field": _mix("abyss", 46, "obsidian"),
    "hover": _mix("abyss", 60, "obsidian"),
    "text": _rgb("ice"),
    "quiet": _mix("ice", 70, "obsidian"),
    "limb": _rgb("emerald"),
    "accent": _rgb("acid"),
    "ok": _rgb("acid"),
    "info": _rgb("cyan"),
    "warn": _rgb("amber"),
    "bad": _rgb("critical"),
    "ok-low": _mix("acid", 26, "obsidian"),  # o corpo da área, embaixo da linha acesa
    "info-low": _mix("cyan", 26, "obsidian"),
}
LOUD = ("accent", "info", "warn", "bad")  # fundos que, sem cor, viram texto invertido

ENTER = "\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[?2004h\x1b[2J"
LEAVE = "\x1b[?1000l\x1b[?1006l\x1b[?2004l\x1b[?7h\x1b[0m\x1b[?25h\x1b[?1049l"
TOUCH_ON, TOUCH_OFF = "\x1b[?1000h\x1b[?1006h", "\x1b[?1000l\x1b[?1006l"
IDLE_S, BUSY_S = 0.5, 0.1
MAX_PASTE = 64 * 1024


class Span(NamedTuple):
    text: str
    ink: str = "text"
    ground: str | None = None  # None: o fundo de quem a contém
    bold: bool = False
    key: str = ""  # com `on`, dá para escolher com as setas e tocar
    on: Callable[[], None] | None = None


Line = list[Span]


# ---- largura e corte ----------------------------------------------------------------------------


def _cell(char: str) -> int:
    if unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def width(text: str) -> int:
    return len(text) if text.isascii() else sum(_cell(char) for char in text)


def safe(text: str) -> str:
    """Nenhum texto de fora manda sequência ao terminal."""
    return text if text.isprintable() else "".join(c if c.isprintable() else " " for c in text)


def cut(text: str, columns: int) -> str:
    text = safe(text)
    if width(text) <= columns:
        return text
    if columns < 1:
        return ""
    kept, used = "", 0
    for char in text:
        used += _cell(char)
        if used > columns - 1:
            break
        kept += char
    return kept + "…"


def wrap(text: str, columns: int) -> list[str]:
    """Quebra entre palavras; palavra maior que a linha é partida."""
    columns = max(4, columns)
    lines: list[str] = []
    for part in text.split("\n"):
        line = ""
        for word in safe(part).split(" "):
            joined = f"{line} {word}" if line else word
            if width(joined) <= columns:
                line = joined
                continue
            if line:
                lines.append(line)
            while width(word) > columns:
                head = ""
                while word and width(head + word[0]) <= columns:
                    head, word = head + word[0], word[1:]
                lines.append(head)
            line = word
        lines.append(line)
    return lines


def fill(line: Iterable[Span], columns: int, ground: str) -> Line:
    """A linha com a largura exata: corta o que sobra, completa o que falta."""
    done: Line = []
    left = columns
    for span in line:
        text = cut(span.text, left)
        if text:
            done.append(span._replace(text=text, ground=span.ground or ground))
            left -= width(text)
        if left <= 0:
            break
    if left > 0:
        done.append(Span(" " * left, ground=ground))
    return done


# ---- cor ----------------------------------------------------------------------------------------


def color_mode(env: Mapping[str, str]) -> str:
    """ "none", "256" ou "true". NO_COLOR vale aqui como vale em todo lugar."""
    if env.get("NO_COLOR"):
        return "none"
    if env.get("COLORTERM", "").lower() in ("truecolor", "24bit") or env.get("TERMUX_VERSION"):
        return "true"
    return "256"


def _nearest(color: Color) -> int:
    steps = (0, 95, 135, 175, 215, 255)
    cube = [min(range(6), key=lambda at, v=value: abs(steps[at] - v)) for value in color]
    grey = min(23, max(0, round((sum(color) / 3 - 8) / 10)))
    near = (steps[cube[0]], steps[cube[1]], steps[cube[2]])

    def far(other: Color) -> int:
        return sum((a - b) ** 2 for a, b in zip(color, other, strict=True))

    level = 8 + 10 * grey
    if far((level, level, level)) < far(near):
        return 232 + grey
    return 16 + 36 * cube[0] + 6 * cube[1] + cube[2]


def _paint(code: int, name: str, mode: str) -> str:
    if mode == "true":
        red, green, blue = COLORS[name]
        return f"{code};2;{red};{green};{blue}"
    return f"{code};5;{_nearest(COLORS[name])}"


def encode(line: Line, mode: str) -> str:
    out = []
    for span in line:
        marks = ["0"]
        if span.bold:
            marks.append("1")
        if mode == "none":
            if span.ground in LOUD:
                marks.append("7")
        else:
            marks += [_paint(38, span.ink, mode), _paint(48, span.ground or "bg", mode)]
        out.append(f"\x1b[{';'.join(marks)}m{span.text}")
    return "".join(out) + "\x1b[0m"


# ---- letra grande e gráfico ---------------------------------------------------------------------

# Cada letra em cinco fileiras; duas fileiras viram uma linha de meios blocos.
GLYPHS = {
    "0": "### #.# #.# #.# ###",
    "1": "##. .#. .#. .#. ###",
    "2": "### ..# ### #.. ###",
    "3": "### ..# ### ..# ###",
    "4": "#.# #.# ### ..# ..#",
    "5": "### #.. ### ..# ###",
    "6": "### #.. ### #.# ###",
    "7": "### ..# ..# ..# ..#",
    "8": "### #.# ### #.# ###",
    "9": "### #.# ### ..# ###",
    "%": "#.# ..# .#. #.. #.#",
    "?": "### ..# .## ... .#.",
    "K": "#..# #.#. ##.. #.#. #..#",
    "R": "###. #..# ###. #.#. #..#",
    "A": ".##. #..# #### #..# #..#",
    "E": "### #.. ##. #.. ###",
    "N": "#..# ##.# #.## #..# #..#",
    "M": "#...# ##.## #.#.# #...# #...#",
    "S": "### #.. ### ..# ###",
    "H": "#.# #.# ### #.# #.#",
    " ": ". . . . .",
}


def big(text: str) -> list[str]:
    """Três linhas de altura. Letra que não existe aqui vira interrogação."""
    letters = [GLYPHS.get(char, GLYPHS["?"]).split() for char in text]
    rows = [".".join(letter[at] for letter in letters) for at in range(5)] + [""]
    rows[5] = "." * len(rows[0])
    blocks = {"##": "█", "#.": "▀", ".#": "▄", "..": " "}
    return [
        "".join(blocks[a + b] for a, b in zip(rows[at], rows[at + 1], strict=True))
        for at in (0, 2, 4)
    ]


def area(values: list[float | None], columns: int, height: int, tone: str) -> list[Line]:
    """Área de 0 a 100, a leitura mais nova à direita. Leitura que falhou fica em branco."""
    if len(values) > columns:
        parts = [values[at * len(values) // columns : (at + 1) * len(values) // columns]
                 for at in range(columns)]  # fmt: skip
        values = [_mean(part) for part in parts]
    levels = [
        0 if value is None else max(1, round(min(100, max(0, value)) * height * 8 / 100))
        for value in values
    ]
    levels = [0] * (columns - len(levels)) + levels
    rows = []
    for row in range(height - 1, -1, -1):
        line: Line = []
        for level in levels:
            cell = min(8, max(0, level - row * 8))
            ink = tone if level <= (row + 1) * 8 else f"{tone}-low"  # só o topo é aceso
            if line and line[-1].ink == ink:
                line[-1] = line[-1]._replace(text=line[-1].text + " ▁▂▃▄▅▆▇█"[cell])
            else:
                line.append(Span(" ▁▂▃▄▅▆▇█"[cell], ink, "bg"))
        rows.append(line)
    return rows


def _mean(values: list[float | None]) -> float | None:
    found = [value for value in values if value is not None]
    return sum(found) / len(found) if found else None


# ---- tecla e toque ------------------------------------------------------------------------------


class Event(NamedTuple):
    kind: str  # "key", "text", "tap" ou "wheel"
    value: str = ""
    row: int = 0
    column: int = 0


NAMED = {
    "A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end", "Z": "backtab",
    "1~": "home", "7~": "home", "4~": "end", "8~": "end", "5~": "pageup", "6~": "pagedown",
}  # fmt: skip
CONTROL = {
    3: "quit", 8: "backspace", 9: "tab", 10: "enter", 12: "redraw", 13: "enter", 21: "clear",
    127: "backspace",
}  # fmt: skip
CSI = re.compile(rb"\x1b\[([0-9;<?]*)([@-~])")
PASTE, PASTED = b"\x1b[200~", b"\x1b[201~"


class Keys:
    """Separa os bytes do terminal em eventos. O que chega pela metade espera o resto."""

    def __init__(self) -> None:
        self._left = b""

    @property
    def waiting(self) -> bool:
        return bool(self._left)

    def feed(self, data: bytes) -> list[Event]:
        self._left += data
        found: list[Event] = []
        while self._left:
            taken = self._one(found)
            if not taken:
                break
            self._left = self._left[taken:]
        return found

    def flush(self) -> list[Event]:
        """Passou o tempo e nada mais chegou: ESC sozinho é a tecla ESC."""
        left, self._left = self._left, b""
        return [Event("key", "escape")] if left == b"\x1b" else []

    def _one(self, found: list[Event]) -> int:
        data = self._left
        first = data[0]
        if first == 0x1B:
            return self._sequence(data, found)
        if first < 0x20 or first == 0x7F:
            if first in CONTROL:
                found.append(Event("key", CONTROL[first]))
            return 1
        size = 1 if first < 0x80 else 2 if first < 0xE0 else 3 if first < 0xF0 else 4
        rest = data[1:size]
        if 0x80 <= first < 0xC2 or first > 0xF4 or any(byte & 0xC0 != 0x80 for byte in rest):
            return 1  # não é UTF-8: joga fora só este byte
        if len(data) < size:
            return 0
        text = data[:size].decode("utf-8", "ignore")
        if text and text.isprintable():
            found.append(Event("text", text))
        return size

    def _sequence(self, data: bytes, found: list[Event]) -> int:
        if data.startswith(PASTE):
            end = data.find(PASTED)
            if end < 0:
                return len(data) if len(data) > MAX_PASTE else 0
            text = data[len(PASTE) : end].decode("utf-8", "replace")
            found.append(Event("text", safe(" ".join(text.split()))))
            return end + len(PASTED)
        if len(data) == 1 or PASTE.startswith(data):
            return 0
        if data[1:2] == b"O":
            if len(data) < 3:
                return 0
            name = NAMED.get(chr(data[2]))
            found += [Event("key", name)] if name else []
            return 3
        if data[1:2] != b"[":
            found.append(Event("key", "escape"))
            return 1
        match = CSI.match(data)
        if match is None:
            return self._broken(data)
        params, last = match[1].decode(), match[2].decode()
        if params.startswith("<"):
            self._mouse(params[1:], last, found)
        elif name := NAMED.get(params + last if last == "~" else last):
            found.append(Event("key", name))
        return match.end()

    @staticmethod
    def _broken(data: bytes) -> int:
        """Quanto descartar de uma sequência que não fechou; 0 espera o resto dela."""
        size = 2
        while size < len(data) and data[size : size + 1] in b"0123456789;<?":
            size += 1
        return size if size < len(data) or size > 32 else 0

    @staticmethod
    def _mouse(params: str, last: str, found: list[Event]) -> None:
        parts = params.split(";")
        if len(parts) != 3 or not all(part.isdigit() for part in parts):
            return
        button, column, row = (int(part) for part in parts)
        if button in (64, 65):
            found.append(Event("wheel", "up" if button == 64 else "down"))
        elif button == 0 and last == "M":
            found.append(Event("tap", row=row - 1, column=column - 1))


# ---- o laço -------------------------------------------------------------------------------------


class Drawable(Protocol):
    done: bool

    @property
    def busy(self) -> bool: ...

    @property
    def touch(self) -> bool: ...

    def tick(self) -> None: ...

    def handle(self, event: Event) -> None: ...

    def paint(self, columns: int, rows: int) -> list[Line]: ...


def require(source: TextIO, target: TextIO, env: Mapping[str, str]) -> None:
    if not (source.isatty() and target.isatty()) or env.get("TERM", "") in ("", "dumb"):
        raise UserError("a tela cheia precisa de um terminal; por SSH, entre com ssh -t")
    try:
        import termios  # noqa: F401 — no Windows não existe
    except ImportError:
        raise UserError("a tela cheia só funciona no Termux, no Linux e no macOS") from None


def run(screen: Drawable, source: TextIO, target: TextIO, env: Mapping[str, str]) -> None:
    """Desenha até `screen.done`. O terminal volta ao que era, aconteça o que acontecer."""
    require(source, target, env)
    import termios
    import tty

    mode, keys, reader = color_mode(env), Keys(), source.fileno()
    before = termios.tcgetattr(reader)
    shown: list[str] = []
    size, touch = (0, 0), False
    try:
        tty.setraw(reader)
        target.write(ENTER)
        while not screen.done:
            screen.tick()
            now = os.get_terminal_size(target.fileno())
            if now != size:
                size, shown = now, []
                target.write("\x1b[0m\x1b[2J")
            if screen.touch != touch:
                touch = screen.touch
                target.write(TOUCH_ON if touch else TOUCH_OFF)
            frame = [encode(line, mode) for line in screen.paint(now.columns, now.lines)]
            for at, line in enumerate(frame):  # só o que mudou: pouca bateria e pouca rede
                if at >= len(shown) or shown[at] != line:
                    target.write(f"\x1b[{at + 1};1H{line}")
            shown = frame
            target.flush()
            wait = BUSY_S if keys.waiting or screen.busy else IDLE_S
            if select.select([reader], [], [], wait)[0]:
                try:
                    data = os.read(reader, 4096)
                except OSError:  # o terminal fechou
                    return
                if not data:
                    return
                events = keys.feed(data)
            else:
                events = keys.flush()
            for event in events:
                if event == Event("key", "redraw"):
                    shown = []
                    target.write("\x1b[2J")
                screen.handle(event)
    finally:
        target.write(LEAVE)
        target.flush()
        termios.tcsetattr(reader, termios.TCSAFLUSH, before)
