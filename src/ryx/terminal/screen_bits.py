"""As peças das telas: número, tempo, cartão, botão, coluna e a cor de cada estado."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from ryx.terminal.term import Line, Span, cut, fill, width, wrap

Data = Mapping[str, Any]
Look = tuple[str, str, str]  # cor, sinal e palavra: a cor nunca fala sozinha
UNKNOWN: Look = ("quiet", "?", "Desconhecido")
SERVICE: dict[str, Look] = {
    "RUNNING": ("ok", "✓", "No ar"),
    "STOPPED": ("quiet", "–", "Parado"),
    "FAILING": ("bad", "×", "Caindo"),
}
TASK: dict[str, Look] = {
    "CREATED": ("info", "·", "Criada"),
    "VALIDATED": ("info", "·", "Validada"),
    "QUEUED": ("info", "○", "Na fila"),
    "RUNNING": ("info", "▸", "Rodando"),
    "SUCCEEDED": ("ok", "✓", "Concluída"),
    "FAILED": ("bad", "×", "Falhou"),
    "CANCELLED": ("quiet", "–", "Cancelada"),
    "PENDING": ("info", "○", "Pendente"),
    "EXPIRED": ("warn", "!", "Venceu"),
}
CHECK: dict[str, Look] = {
    "ok": ("ok", "✓", "Certo"),
    "warn": ("warn", "!", "Aviso"),
    "fail": ("bad", "×", "Falha"),
}
JOB: dict[str, Look] = {
    "RUNNING": ("info", "▸", "Rodando"),
    "DONE": ("ok", "✓", "Pronto"),
    "FAILED": ("warn", "!", "Terminou com problema"),
    "STOPPED": ("quiet", "–", "Parada"),
}
ADAPTER: dict[str, Look] = {
    "HEALTHY": ("ok", "✓", "Pronto"),
    "DISABLED": ("quiet", "–", "Desligado"),
    "CONFIGURATION_REQUIRED": ("warn", "!", "Falta configurar"),
    "AUTHENTICATION_REQUIRED": ("warn", "!", "Falta entrar na conta"),
    "UNAVAILABLE": ("bad", "×", "Indisponível"),
    "FAILED": ("bad", "×", "Falhou"),
}
PRESENCE: dict[str, Look] = {
    "ONLINE": ("ok", "✓", "Respondeu"),
    "OFFLINE": ("bad", "×", "Não respondeu"),
}
BRAIN = {
    "rules": ("Regras fixas", "Responde aqui mesmo, sem modelo e sem rede."),
    "llama": ("Modelo daqui", "Fala com o llama-server que você ligar. Nada sai do aparelho."),
    "colab": ("Google Colab", "Usa o modelo do seu notebook. O pedido sai pelo seu túnel."),
    "claude": ("Claude Code", "Usa a sua conta: o pedido sai do aparelho e gasta crédito."),
    "grok": ("Grok", "Modelo da xAI, com a sua chave: o pedido sai do aparelho e é cobrado."),
    "mesh": ("Outro aparelho seu", "Um aparelho do seu mesh empresta o modelo dele."),
}
TWO_COLUMNS = 92  # daí para cima, as chapas ficam lado a lado
TOP, RECENT = 5, 4


def brain_name(name: str) -> str:
    """O nome para mostrar: `conta:groq` é a conta que a pessoa chamou de groq."""
    return BRAIN[name][0] if name in BRAIN else name.removeprefix("conta:")


def number(value: float, digits: int = 0) -> str:
    text = f"{value:,.{digits}f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return text.rstrip("0").rstrip(",") if digits else text


def size(mb: float) -> str:
    return f"{number(mb / 1024, 1)} GB" if mb >= 1024 else f"{number(mb)} MB"


def plural(count: int, one: str, many: str) -> str:
    return f"{number(count)} {one if count == 1 else many}"


def span(seconds: float) -> str:
    if seconds < 60:
        return "menos de 1 min"
    if seconds < 3600:
        return f"{int(seconds // 60)} min"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h"
    return plural(int(seconds // 86400), "dia", "dias")


def _moment(value: object) -> datetime | None:
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, UTC)
        found = datetime.fromisoformat(str(value))
    except (ValueError, OverflowError, OSError):
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def ago(value: object, now: datetime) -> str:
    at = _moment(value)
    if at is None:
        return "data desconhecida"
    seconds = (now - at).total_seconds()
    return f"daqui a {span(-seconds)}" if seconds < 0 else f"há {span(seconds)}"


def clock(value: object, seconds: bool = False) -> str:
    at = _moment(value)
    return at.astimezone().strftime("%H:%M:%S" if seconds else "%H:%M") if at else "?"


def used(free: float | None, total: float | None) -> float | None:
    return None if free is None or not total else round(100 - 100 * free / total)


def blank(columns: int, ground: str = "bg") -> Line:
    return [Span(" " * columns, ground=ground)]


def look(kind: Look, extra: str = "") -> Line:
    return [Span(f"{kind[1]} ", kind[0], bold=True), Span(kind[2] + extra, bold=True)]


def text(value: str, columns: int, ink: str = "text", bold: bool = False) -> list[Line]:
    return [[Span(line, ink, bold=bold)] for line in wrap(value, columns)]


def button(key: str, label: str, on: Callable[[], None], tone: str = "text") -> Span:
    return Span(f" {label} ", tone, "hover", True, key, on)


def flow(buttons: list[Span], columns: int) -> list[Line]:
    """Botões lado a lado; os que não cabem descem, com uma linha de folga para o dedo."""
    lines: list[Line] = [[]]
    taken = 0
    for item in buttons:
        need = width(item.text) + (1 if lines[-1] else 0)
        if lines[-1] and taken + need > columns:
            lines += [[], []]
            taken, need = 0, width(item.text)
        if lines[-1]:
            lines[-1].append(Span(" "))
        lines[-1].append(item)
        taken += need
    return lines


def press(line: Line, columns: int, key: str, on: Callable[[], None]) -> Line:
    """A linha inteira vira um botão."""
    return [item._replace(key=key, on=on) for item in fill(line, columns, "surface")]


def airy(rows: list[Line], columns: int) -> list[Line]:
    """Em tela estreita quem escolhe é o dedo: uma linha de folga entre uma opção e outra."""
    if columns >= 58:
        return rows
    return [line for row in rows for line in (row, [])][:-1]


def ends(left: Line, right: Line, columns: int) -> Line:
    """Uma ponta em cada lado; se não cabe tudo, quem perde é a esquerda."""
    tail = sum(width(item.text) for item in right)
    return [*fill(left, max(0, columns - tail - 1), "surface"), Span(" "), *right]


def pad(columns: int) -> int:
    return 2 if columns >= 60 else 1


def inside(columns: int) -> int:
    return columns - 2 * pad(columns)


def card(title: str, body: list[Line], columns: int) -> list[Line]:
    """Chapa com o canto cortado, como na página."""
    side = Span(" " * pad(columns))
    top = fill([Span("▌", "limb"), Span(title, bold=True)], columns - 2, "surface")
    lines = [[*top, Span("  ", ground="bg")], blank(columns, "surface")]
    lines += [fill([side, *line], columns, "surface") for line in body]
    return [*lines, blank(columns, "surface"), blank(columns)]


def beside(left: list[Line], right: list[Line], one: int, two: int) -> list[Line]:
    rows = []
    for at in range(max(len(left), len(right))):
        a = left[at] if at < len(left) else blank(one)
        b = right[at] if at < len(right) else blank(two)
        rows.append([*a, Span(" ", ground="bg"), *b])
    return rows


def split(columns: int) -> tuple[int, int]:
    one = (columns - 1) * 3 // 5
    return one, columns - 1 - one


def section(data: Data | None, columns: int, build: Callable[[], list[Line]]) -> list[Line]:
    if data is None:
        return text("Medindo…", columns, "quiet")
    if data["status"] == "error":
        return [look(("bad", "×", "Não deu para ler")), *text(str(data["detail"]), columns)]
    if data["status"] == "off":
        return text(str(data["detail"]), columns, "quiet")
    return build()


def short(value: str, columns: int) -> str:
    """Fim do texto digitado, que é onde está o cursor."""
    while width(value) > columns:
        value = value[1:]
    return cut(value, columns)
