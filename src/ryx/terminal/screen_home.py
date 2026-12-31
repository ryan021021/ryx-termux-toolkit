"""A tela de início do terminal."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ryx.terminal.screen_bits import (
    CHECK,
    RECENT,
    TOP,
    TWO_COLUMNS,
    UNKNOWN,
    Data,
    Look,
    beside,
    blank,
    card,
    clock,
    ends,
    flow,
    inside,
    number,
    pad,
    plural,
    section,
    size,
    span,
    split,
    text,
    used,
)
from ryx.terminal.screen_views import _processes, _services, _tasks
from ryx.terminal.term import Line, Span, area, big, fill, width, wrap

if TYPE_CHECKING:
    from ryx.terminal.screen import Screen


def server_title(server: Data) -> Look:
    if server["status"] != "ok":
        return ("quiet", "?", "Estado do servidor desconhecido")
    if not server["supported"]:
        return ("quiet", "–", "Este sistema não é um servidor ryx")
    if not server["installed"]:
        return ("warn", "!", "Falta preparar o servidor")
    states = [item["state"] for item in server["services"]]
    if "FAILING" in states:
        return ("bad", "×", "Tem serviço caindo")
    if server["supervisor"] is False:
        return ("bad", "×", "Supervisor desligado")
    if "RUNNING" in states:
        return ("ok", "✓", "Servidor no ar")
    return ("warn", "!", "Servidor parado")


def _hero(app: Screen, columns: int, room: int) -> list[Line]:
    server = app.state["server"]
    inner = inside(columns)
    lines: list[Line] = []
    mark = big("KRAKEN MESH")
    if room >= 26 and width(mark[0]) <= inner:
        lines += [*([Span(row, "accent")] for row in mark), []]
    tone, sign, title = server_title(server)
    lines.append([Span(f"{sign} ", tone, bold=True), Span(title, bold=True)])
    if server["status"] == "ok" and server["installed"]:
        services = server["services"]
        up = [item["name"] for item in services if item["state"] == "RUNNING"]
        said = f"{len(up)} de {plural(len(services), 'serviço', 'serviços')} no ar. "
        if server["uptime_s"] is not None:
            said += f"Ligado há {span(server['uptime_s'])}. "
        said += "Liga junto com o celular." if server["boot"] else "Não liga junto com o celular."
        lines += text(said, inner, "quiet")
        if "sshd" in up and server["address"] and server["user"]:
            enter = f"ssh -p {server['ssh_port']} {server['user']}@{server['address']}"
            lines.append([Span("Entrar: ", "quiet"), Span(enter, "info")])
        elif "sshd" in up and server["mobile_only"]:
            lines += text(
                "Só nos dados móveis, ninguém entra por SSH. Ligue o Wi-Fi.", inner, "warn"
            )
    elif server["status"] == "ok" and server["supported"]:
        lines += text("Instale antes: pkg install termux-services openssh", inner, "quiet")
    elif server["status"] != "ok":
        lines += text(str(server["detail"]), inner, "quiet")
    lines.append([])
    lines += flow(
        [
            app.doing("doctor", "Diagnóstico", "accent"),
            app.doing("backup.create", "Backup"),
            app.doing("tasks.run", "Rodar fila"),
            app.doing("node.check", "Medir mesh"),
        ],
        inner,
    )
    side = Span(" " * pad(columns))
    return [blank(columns), *(fill([side, *line], columns, "bg") for line in lines), blank(columns)]


def _chart(app: Screen, columns: int, key: str, tone: str, note: str) -> list[Line]:
    inner = inside(columns)
    values = [point[key] for point in app.pulses]
    now = values[-1] if values else None
    found = [value for value in values if value is not None]
    digits = big("?" if now is None else f"{round(now)}%")
    left = inner - width(digits[0]) - 1
    reach = f"de {round(min(found))}% a {round(max(found))}%" if len(found) > 1 else ""
    said = [Span(note), Span(reach, "quiet"), Span("")]
    hot = "warn" if key == "memory" and now is not None and now > 85 else "text"
    body = [
        [*fill([label], left, "surface"), Span(" "), Span(row, hot)]
        for label, row in zip(said, digits, strict=True)
    ]
    body.append([])
    body += area(values, inner, 5, tone)
    if app.pulses:
        start = Span(clock(app.pulses[0]["at"]), "quiet")
        body.append(ends([start], [Span("agora", "quiet")], inner))
    return body


def _live(app: Screen, columns: int) -> list[Line]:
    free, total = app.pulse.get("memory_free_mb"), app.pulse.get("memory_total_mb")
    memory = "desconhecida" if free is None or not total else f"{size(free)} livres"
    cpu = "só o Termux" if app.pulse.get("only_termux") else "este sistema"
    one = _chart(app, columns, "memory", "ok", memory)
    two = _chart(app, columns, "cpu", "info", cpu)
    return [*card("Memória agora", one, columns), *card("Processador agora", two, columns)]


def _gauge(
    name: str, percent: float | None, value: str, note: str, bad: bool, columns: int
) -> list[Line]:
    if percent is None:
        return [ends([Span(name, bold=True)], [Span("desconhecido", "quiet")], columns)]
    full = round(columns * min(100, max(0, percent)) / 100)
    tone = "warn" if bad else "ok"
    return [
        ends(
            [Span(name, bold=True), Span(f"  {note}", "quiet")],
            [Span(value, "warn" if bad else "text", bold=True)],
            columns,
        ),
        [Span("█" * full, tone), Span("░" * (columns - full), "limb")],
    ]


def _device(app: Screen, columns: int) -> list[Line]:
    node, server = app.state["node"], app.state["server"]

    def build() -> list[Line]:
        lines: list[Line] = []
        if node["mobile"] is not False:
            battery, heat = node["battery_percent"], node["temperature_c"]
            plugged = {True: "na tomada", False: "fora da tomada", None: "tomada desconhecida"}
            low = battery is not None and battery < 20
            lines += _gauge(
                "Bateria", battery, f"{battery}%", plugged[node["charging"]], low, columns
            )
            warm = heat is not None and heat > 42
            shown = "" if heat is None else f"{number(heat, 1)} °C"
            lines += _gauge("Temperatura", heat, shown, "da bateria", warm, columns)
        total = server.get("disk_total_mb")
        disk = used(node["disk_free_mb"], total)
        free = "" if disk is None else f"{size(node['disk_free_mb'])} livres"
        lines += _gauge("Disco", disk, f"{disk}%", free, (disk or 0) > 90, columns)
        load = server.get("load_percent")
        if load is not None:
            cores = plural(server.get("cores") or 0, "núcleo", "núcleos")
            lines += _gauge("Carga", load, f"{load}%", cores, load > 90, columns)
        return lines

    return section(node, columns, build)


def _alerts(app: Screen, columns: int) -> list[Line]:
    health = app.state["health"]

    def build() -> list[Line]:
        found = [item for item in health["checks"] if item["status"] != "ok"]
        if not found:
            passed = plural(len(health["checks"]), "checagem passou", "checagens passaram")
            return text(f"Nada. {passed}.", columns, "quiet")
        lines: list[Line] = []
        for item in sorted(found, key=lambda one: one["status"] != "fail")[:RECENT]:
            tone, sign, _word = CHECK.get(item["status"], UNKNOWN)
            for at, row in enumerate(wrap(f"{item['name']}: {item['detail']}", columns - 2)):
                lines.append([Span("  " if at else f"{sign} ", tone, bold=True), Span(row)])
            if item["fix"]:
                lines += [[Span("  "), *row] for row in text(item["fix"], columns - 2, "quiet")]
        return lines

    return section(health, columns, build)


def home(app: Screen, columns: int, room: int) -> list[Line]:
    def cards(at: int, *names: str) -> list[Line]:
        inner = inside(at)
        made = {
            "live": lambda: _live(app, at),
            "device": lambda: card("Aparelho", _device(app, inner), at),
            "alerts": lambda: card("Para resolver", _alerts(app, inner), at),
            "services": lambda: card("Serviços", _services(app, inner, short=True), at),
            "tasks": lambda: card("Últimas tarefas", _tasks(app, inner, RECENT), at),
            "heavy": lambda: card("O que mais pesa", _processes(app, inner, TOP), at),
        }
        return [line for name in names for line in made[name]()]

    top = _hero(app, columns, room)
    if columns < TWO_COLUMNS:
        order = ("alerts", "live", "device", "services", "heavy", "tasks")
        return [*top, *app.doors(columns), *cards(columns, *order)]
    one, two = split(columns)
    left = cards(one, "live", "services")
    right = [*app.doors(two), *cards(two, "alerts", "device", "heavy", "tasks")]
    return [*top, *beside(left, right, one, two)]
