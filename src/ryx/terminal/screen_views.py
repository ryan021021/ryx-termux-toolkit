"""Cada seção da tela cheia do terminal, em linhas prontas. Quem navega e quem age é `screen`.

As mesmas regras da página: valor `None` não foi medido e aparece como "desconhecido"; seção que
falhou diz o motivo; nada aqui inventa número.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from ryx.terminal.term import Line, Span, area, big, cut, fill, width, wrap

if TYPE_CHECKING:
    from ryx.terminal.screen import Screen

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


def brain_name(name: str) -> str:
    """O nome para mostrar: `conta:groq` é a conta que a pessoa chamou de groq."""
    return BRAIN[name][0] if name in BRAIN else name.removeprefix("conta:")


CANNOT_TALK = ("CONFIGURATION_REQUIRED", "DISABLED")
PROFILE = {"personal": "Pessoal", "worker": "Trabalho", "dedicated": "Dedicado"}
TOP, RECENT = 5, 4
TWO_COLUMNS = 92  # daí para cima, as chapas ficam lado a lado


# ---- palavras e números -------------------------------------------------------------------------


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


# ---- peças --------------------------------------------------------------------------------------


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


# ---- início -------------------------------------------------------------------------------------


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


# ---- serviços, tarefas e mesh -------------------------------------------------------------------


def _services(app: Screen, columns: int, short: bool = False) -> list[Line]:
    server = app.state["server"]

    def build() -> list[Line]:
        if not server["supported"]:
            return text("Este sistema não tem o supervisor do Termux.", columns, "quiet")
        if not server["installed"]:
            return text("Aparecem aqui depois de instalar o supervisor.", columns, "quiet")
        if not server["services"]:
            return text("Nenhum serviço cadastrado.", columns, "quiet")
        rank = {"FAILING": 0, "RUNNING": 1}
        lines: list[Line] = []
        for item in sorted(server["services"], key=lambda one: rank.get(one["state"], 2)):
            tone, sign, word = SERVICE.get(item["state"], UNKNOWN)
            left = [Span(f"{sign} ", tone, bold=True), Span(item["name"], bold=True)]
            up = item["state"] == "RUNNING" and item["seconds"] is not None
            right = f"há {span(item['seconds'])}" if up else word.lower()
            if not short:
                right += " · liga sozinho" if item["enabled"] else " · só à mão"
            name = item["name"]

            def show(name: str = name) -> None:
                app.open_service(name)

            row = ends(left, [Span(right, "quiet"), Span(" ›", "info")], columns)
            lines.append(press(row, columns, f"svc:{name}", show))
            if not short and columns < 58:
                lines.append([])
            if not short and item["detail"]:
                lines += [[Span("  "), *row] for row in text(item["detail"], columns - 2, "warn")]
        return lines

    return section(server, columns, build)


def services(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    buttons = [
        app.doing("server.status", "Conferir tudo", "accent"),
        app.doing("server.boot.install", "Ligar com o celular"),
        app.doing("server.setup", "Preparar SSH"),
    ]
    body = [*flow(buttons, inner), [], *_services(app, inner)]
    body += [[], *text("Abra um serviço para ligar, parar ou ver o registro.", inner, "quiet")]
    body += text("Cadastrar um programa novo é pelo terminal:", inner, "quiet")
    body.append([Span("ryx server create --help", "info")])
    return card("Serviços", body, columns)


def _tasks(app: Screen, columns: int, limit: int | None = None) -> list[Line]:
    tasks = app.state["tasks"]

    def build() -> list[Line]:
        if not tasks["total"]:
            return text("Nenhuma tarefa ainda.", columns, "quiet")
        lines: list[Line] = []
        for item in tasks["items"][:limit]:
            tone, sign, word = TASK.get(item["state"], UNKNOWN)
            if item["lease_expired"]:
                tone, sign, word = "warn", "!", "Prazo vencido"
            left = [Span(f"{sign} ", tone, bold=True), Span(f"{word}  "), Span(item["kind"])]
            left.append(Span(f" {item['input']}", "quiet"))
            row = ends(left, [Span(ago(item["updated_at"], app.now()), "quiet")], columns)
            task_id = item["id"]

            def show(task_id: str = task_id) -> None:
                app.open_task(task_id)

            lines.append(press(row, columns, f"task:{task_id}", show))
        if limit is None and tasks["total"] > len(tasks["items"]):
            more = f"As {len(tasks['items'])} mais novas de {number(tasks['total'])}."
            lines += [[], *text(more, columns, "quiet")]
        return lines

    return section(tasks, columns, build)


def tasks(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    buttons = [
        app.doing("tasks.submit", "Criar tarefa", "accent"),
        app.doing("tasks.run", "Rodar a fila"),
        app.doing("scheduler.run", "Rodar no melhor aparelho"),
        app.doing("scheduler.explain", "Onde rodaria?"),
    ]
    outbox = app.state["outbox"]

    def sent() -> list[Line]:
        if not outbox["total"]:
            return text("Nenhum pedido enviado a outro nó.", inner, "quiet")
        lines: list[Line] = []
        for item in outbox["items"]:
            tone, sign, word = TASK.get(item["state"], UNKNOWN)
            lines.append([Span(f"{sign} ", tone, bold=True), Span(f"{word}  {item['kind']} "),
                          Span(f"para {app.peer_name(item['peer'])}", "quiet")])  # fmt: skip
            if item["error"]:
                lines += [[Span("  "), *row] for row in text(item["error"], inner - 2, "quiet")]
        if outbox["counts"].get("PENDING"):
            lines += [[], [app.doing("node.sync", "Tentar de novo")]]
        return lines

    body = [*flow(buttons, inner), [], *airy(_tasks(app, inner), inner)]
    return [
        *card("Tarefas deste aparelho", body, columns),
        *card("Pedidos a outros aparelhos", section(outbox, inner, sent), columns),
    ]


def mesh(app: Screen, columns: int, _room: int) -> list[Line]:
    found, node = app.state["mesh"], app.state["node"]
    inner = inside(columns)

    def build() -> list[Line]:
        if not found["node_id"]:
            said = "Junte outros celulares a este servidor. Primeiro ele precisa de uma identidade."
            return [*text(said, inner), [], [app.doing("node.init", "Criar identidade", "accent")]]
        active = [peer for peer in found["peers"] if peer["state"] == "AUTHORIZED"]
        heard = sum(peer["presence"] == "ONLINE" for peer in active)
        said = "Só este aparelho, por enquanto."
        if active:
            said = f"{plural(len(active), 'aparelho pareado', 'aparelhos pareados')} com este. "
            said += f"{plural(heard, 'respondeu', 'responderam')} na última conferência."
        lines = text(said, inner, bold=True)
        own = [f"{size(node[key])} {word}" for key, word in
               (("mem_total_mb", "de memória"), ("disk_free_mb", "livres no disco"))
               if node.get(key) is not None]  # fmt: skip
        if own:
            split_note = "O mesh reparte tarefas; memória não soma."
            lines += text(f"Este traz {' e '.join(own)}. {split_note}", inner, "quiet")
        lines.append([])
        lines += flow(
            [
                app.doing("node.check", "Medir quem está no ar", "accent"),
                app.doing("node.submit", "Mandar tarefa"),
                app.doing("node.identity", "Ver identidade"),
                app.doing("node.sync", "Reenviar pedidos"),
            ],
            inner,
        )
        lines += [[], *text("Parear é no terminal, com a tela dos dois à vista:", inner, "quiet")]
        lines.append([Span("ryx node pair --help", "info")])
        return lines

    def peers() -> list[Line]:
        lines: list[Line] = []
        for item in found["waiting"]:
            said = f"{item['name']} não pode mais rodar {item['kind']} aqui: libere de novo."
            lines += [look(("warn", "!", "Liberação sem valor")), *text(said, inner)]
            if item["can_renew"]:
                given = {"peer": item["peer"], "kind": item["kind"]}
                lines.append([app.doing("node.grant", "Liberar de novo", given=given)])
            lines.append([])
        for peer in found["peers"]:
            revoked = peer["state"] != "AUTHORIZED"
            kind = PRESENCE.get(peer["presence"] or "", ("quiet", "?", "sem notícia"))
            tone, sign, word = ("quiet", "–", "Revogado") if revoked else kind
            left = [Span(f"{sign} ", tone, bold=True), Span(peer["name"], bold=True)]
            right = [Span(word.lower(), "quiet"), Span(" ›", "info")]
            peer_id = peer["id"]

            def show(peer_id: str = peer_id) -> None:
                app.open_peer(peer_id)

            lines.append(press(ends(left, right, inner), inner, f"peer:{peer_id}", show))
        return lines or text("Nenhum outro aparelho pareado.", inner, "quiet")

    return [
        *card("Mesh", section(found, inner, build), columns),
        *card("Aparelhos", airy(section(found, inner, peers), inner), columns),
    ]


# ---- conversa -----------------------------------------------------------------------------------


def talk(app: Screen, columns: int, _room: int) -> list[Line]:
    ai = app.state["ai"]
    inner = inside(columns)

    def build() -> list[Line]:
        picks = []
        for item in ai["adapters"]:
            name = item["name"]

            def pick(name: str = name) -> None:
                app.chosen = name

            on = name == app.chosen
            label = f"{'●' if on else '○'} {brain_name(name)}"
            picks.append(button(f"brain:{name}", label, pick, "accent" if on else "text"))
        lines = flow(picks, inner)
        chosen = app.adapter()
        if chosen is None:
            return lines
        state = chosen["state"]
        kind = ("info", "·", "Configurado") if state is None else ADAPTER.get(state, UNKNOWN)
        lines += [[], look(kind), *text(BRAIN.get(app.chosen, ("", ""))[1], inner, "quiet")]
        if state in CANNOT_TALK:
            lines += text(chosen["detail"], inner, "quiet")
        ticks = []
        if chosen["external"]:
            ticks.append(app.tick_box("share", "O pedido pode sair do aparelho"))
        if not chosen["external"] and app.chosen != "rules":
            ticks.append(app.tick_box("heavy", "Pode rodar modelo pesado aqui"))
        return [*lines, [], *flow(ticks, inner)] if ticks else lines

    lines = card("Quem responde", section(ai, inner, build), columns)
    for item in app.chat["messages"]:
        lines += [*_message(item, columns), blank(columns)]
    if not app.chat["messages"]:
        said = "Pergunte alguma coisa. A conversa fica só na memória e some quando a tela fecha."
        lines += [fill([Span(" "), *row], columns, "bg") for row in text(said, columns - 2)]
    if app.chat["busy"]:
        lines.append(fill([Span(" ▸ ", "info"), Span("Escrevendo…", "quiet")], columns, "bg"))
    elif app.chat["messages"]:
        clear = button("chat:clear", "Apagar conversa", app.clear_chat)
        lines.append(fill([Span(" "), clear], columns, "bg"))
    return lines


def _message(item: Data, columns: int) -> list[Line]:
    mine = item["role"] in ("user", "unanswered")
    who = "Você" if mine else BRAIN.get(item["adapter"], (item["adapter"], ""))[0]
    head = " · ".join(part for part in (who, item["note"]) if part)
    tone = "bad" if item["role"] == "error" else "limb" if mine else "accent"
    ground = "field" if mine else "bg"
    bar = Span("▌ ", tone)
    lines = [fill([bar, Span(head, "quiet")], columns, ground)]
    code = False
    for row in str(item["text"]).split("\n"):
        if row.lstrip().startswith("```"):
            code = not code
            continue
        inside_ground = "surface" if code else ground
        lines += [
            fill([bar, Span(part, "info" if code else "text")], columns, inside_ground)
            for part in wrap(row, columns - 3)
        ]
    return lines


# ---- ações, processos, sistema e registro -------------------------------------------------------


def actions(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    lines = card("Achar uma ação", [app.field("find", "parte do nome", inner)], columns)
    if app.jobs:
        rows = []
        for job in app.jobs[:RECENT]:
            tone, sign, word = JOB.get(job["state"], UNKNOWN)
            mode = " (simulação)" if job["mode"] == "simulate" else ""
            left = [Span(f"{sign} ", tone, bold=True), Span(job["title"] + mode)]
            job_id = job["id"]

            def show(job_id: str = job_id) -> None:
                app.open_job(job_id)

            row = ends(left, [Span(word.lower(), "quiet"), Span(" ›", "info")], inner)
            rows.append(press(row, inner, f"job:{job_id}", show))
        lines += card("Últimas execuções", rows, columns)
    if app.catalog is None:
        return [*lines, *card("Ações", text("Carregando…", inner, "quiet"), columns)]
    wanted = app.texts.get("find", "").casefold().split()
    found = [
        item
        for item in app.catalog
        if all(
            word in f"{item['title']} {item['about']} {item['group']}".casefold() for word in wanted
        )
    ]
    if not found:
        return [*lines, *card("Ações", text("Nenhuma com esse nome.", inner, "quiet"), columns)]
    for group in dict.fromkeys(item["group"] for item in found):
        body: list[Line] = []
        for item in (one for one in found if one["group"] == group):
            action = item["id"]

            def show(action: str = action) -> None:
                app.open_action(action)

            tone = "bad" if item["danger"] else "text"
            row = ends([Span(item["title"], tone, bold=True)], [Span("›", "info")], inner)
            body.append(press(row, inner, f"act:{action}", show))
            for part in wrap(item["about"], inner):
                body.append(press([Span(part, "quiet")], inner, f"act:{action}", show))
            body.append([])
        lines += card(group, body[:-1], columns)
    return lines


def _processes(app: Screen, columns: int, limit: int | None = None) -> list[Line]:
    found = app.pulse.get("processes")
    if found is None:
        said = "Medindo…" if not app.pulse else "Este sistema não deixa listar os processos."
        return text(said, columns, "quiet")
    since = columns >= 64
    name = columns - 8 - 9 - (16 if since else 0)
    head = f"{'Programa':<{name}}{'CPU':>8}{'Memória':>9}" + (f"{'Ligado há':>16}" if since else "")
    lines: list[Line] = [[Span(head, "quiet")]]
    for item in found[:limit]:
        cpu = "…" if item["cpu_percent"] is None else f"{number(item['cpu_percent'], 1)}%"
        up = "" if item["seconds"] is None else span(item["seconds"])
        lines.append(
            [
                *fill([Span(item["name"], bold=True)], name, "surface"),
                Span(f"{cpu:>8}", "info"),
                Span(f"{size(item['memory_mb']):>9}"),
                Span(f"{up:>16}" if since else "", "quiet"),
            ]
        )
    return lines


def processes(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    body = _processes(app, inner)
    if app.pulse.get("processes") is not None:
        said = plural(app.pulse["process_count"], "processo", "processos")
        if app.pulse["only_termux"]:
            said += " do Termux. O Android esconde os dos outros apps"
        body += [[], *text(f"{said}. Os argumentos não aparecem: podem ter senha.", inner, "quiet")]
    return card("Rodando agora", body, columns)


def system(app: Screen, columns: int, _room: int) -> list[Line]:
    state = app.state
    health, backups, policy, gates = (
        state[name] for name in ("health", "backups", "policy", "gates")
    )

    def facts(rows: list[tuple[str, str]], at: int) -> list[Line]:
        return [ends([Span(name, "quiet")], [Span(value, bold=True)], at) for name, value in rows]

    def checks(at: int) -> list[Line]:
        lines: list[Line] = []
        for item in health["checks"]:
            tone, sign, _word = CHECK.get(item["status"], UNKNOWN)
            name = Span(f"{item['name']}  ", bold=True)
            lines.append([Span(f"{sign} ", tone, bold=True), name, Span(item["detail"], "quiet")])
        return lines

    def limits(at: int) -> list[Line]:
        found = policy["limits"]
        rows = [
            ("Perfil", PROFILE.get(policy["profile"], str(policy["profile"]))),
            ("Tarefa pesada", "aceita" if found["heavy"] else "não aceita"),
            ("Bateria mínima fora da tomada", f"{found['min_battery_percent']}%"),
            ("Teto de gasto da IA", f"US$ {number(policy['ai_max_usd'], 2) or '0'}"),
        ]
        return facts(rows, at)

    def saved(at: int) -> list[Line]:
        lines = flow(
            [
                app.doing("backup.create", "Fazer backup", "accent"),
                app.doing("backup.verify", "Conferir um"),
                app.doing("backup.prune", "Apagar antigos"),
            ],
            at,
        )
        lines.append([])
        if not backups["items"]:
            return [*lines, *text("Nenhum backup ainda.", at, "quiet")]
        for item in backups["items"]:
            when = Span(ago(item["at"], app.now()), "quiet")
            lines.append(ends([Span(item["name"])], [when], at))
        return lines

    def allowed(at: int) -> list[Line]:
        lines: list[Line] = []
        for item in gates["items"]:
            kind = CHECK["ok"] if item["ok"] else ("quiet", "–", "")
            lines.append([Span(f"{kind[1]} ", kind[0], bold=True), Span(item["name"], bold=True)])
            lines += [[Span("  "), *row] for row in text(item["detail"], at - 2, "quiet")]
        return lines

    def cards(at: int, *made: tuple[str, Data, Callable[[int], list[Line]]]) -> list[Line]:
        inner = inside(at)
        lines: list[Line] = []
        for title, data, build in made:

            def body(build: Callable[[int], list[Line]] = build) -> list[Line]:
                return build(inner)

            lines += card(title, section(data, inner, body), at)
        return lines

    left = (("Checagens", health, checks), ("Backups", backups, saved))
    right = (("Limites", policy, limits), ("O que este sistema libera", gates, allowed))
    if columns < TWO_COLUMNS:
        return cards(columns, *left, *right)
    one, two = split(columns)
    return beside(cards(one, *left), cards(two, *right), one, two)


def log(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    server = app.state["server"]
    names = ["", *(item["name"] for item in server.get("services", []))]
    picks = []
    for name in names:

        def pick(name: str = name) -> None:
            app.open_log(name)

        on = name == app.source
        picks.append(button(f"log:{name}", name or "ryx", pick, "accent" if on else "text"))
    body = [*flow(picks, inner), [], app.field("grep", "filtrar as linhas", inner), []]
    found = app.log_lines
    if found is None:
        body += text("Lendo…", inner, "quiet")
    elif found.get("status") == "error":
        body += section(found, inner, list)
    elif not found["exists"]:
        said = "Este serviço ainda não gravou registro."
        if not app.source:
            said = "O ryx só grava registro com RYX_LOG_FILE=1."
        body += text(said, inner, "quiet")
    else:
        wanted = app.texts.get("grep", "").casefold()
        rows = [row for row in reversed(found["lines"]) if wanted in row.casefold()]
        if not rows:
            body += text("Nenhuma linha.", inner, "quiet")
        for row in rows:
            tone = "bad" if "ERROR" in row else "warn" if "WARN" in row else "text"
            body += [[Span(part, tone)] for part in wrap(row, inner)]
    return card("Registro, do mais novo para o mais antigo", body, columns)


# ---- folhas: o que abre por cima ----------------------------------------------------------------


def service_sheet(app: Screen, name: str, columns: int) -> list[Line]:
    inner = inside(columns)
    found = [item for item in app.state["server"].get("services", []) if item["name"] == name]
    if not found:
        return card(name, text("Esse serviço não está mais na lista.", inner), columns)
    item = found[0]
    since = f" há {span(item['seconds'])}" if item["seconds"] is not None else ""
    body = [look(SERVICE.get(item["state"], UNKNOWN), since)]
    body += text("Liga sozinho." if item["enabled"] else "Só liga à mão.", inner, "quiet")
    if item["detail"]:
        body += text(item["detail"], inner, "warn")

    def order(action: str, label: str, tone: str = "text") -> Span:
        return button(f"do:{action}", label, lambda: app.order(name, action), tone)

    if item["state"] == "STOPPED":
        buttons = [order("start", "Ligar", "accent")]
    else:
        buttons = [order("restart", "Religar"), order("stop", "Parar", "bad")]
    auto = ("disable", "Não ligar sozinho") if item["enabled"] else ("enable", "Ligar sozinho")
    buttons += [order(*auto), button("do:log", "Ver registro", lambda: app.open_log(name))]
    return card(name, [*body, [], *flow(buttons, inner)], columns)


def task_sheet(app: Screen, task_id: str, columns: int) -> list[Line]:
    inner = inside(columns)
    found = [item for item in app.state["tasks"].get("items", []) if item["id"] == task_id]
    if not found:
        return card("Tarefa", text("Essa tarefa não está mais na lista.", inner), columns)
    item = found[0]
    body = [look(TASK.get(item["state"], UNKNOWN)), *text(f"{item['kind']} {item['input']}", inner)]
    if item["origin"]:
        body += text(f"Pedida por {app.peer_name(item['origin'])}.", inner, "quiet")
    if item["error"]:
        body += text(item["error"], inner, "warn")
    body.append([])
    for step in item["history"]:
        word = TASK.get(step["to"], UNKNOWN)[2]
        body += text(f"{clock(step['at'], True)}  {word} ({step['why']})", inner, "quiet")
    label = "Ver resultado" if item["has_result"] else "Ver tudo"
    buttons = [app.doing("tasks.show", label, given={"task": task_id})]
    if item["can_cancel"]:
        buttons.append(button("do:cancel", "Cancelar", lambda: app.cancel(task_id), "bad"))
    return card(f"Tarefa {task_id}", [*body, [], *flow(buttons, inner)], columns)


def peer_sheet(app: Screen, peer_id: str, columns: int) -> list[Line]:
    inner = inside(columns)
    found = [item for item in app.state["mesh"].get("peers", []) if item["id"] == peer_id]
    if not found:
        return card("Aparelho", text("Esse aparelho não está mais na lista.", inner), columns)
    peer = found[0]
    if peer["state"] != "AUTHORIZED":
        said = [look(("quiet", "–", "Revogado, sem acesso")), *text(f"Id {peer_id}", inner)]
        return card(peer["name"], said, columns)
    seen = peer["seen_seconds_ago"]
    body = [look(PRESENCE.get(peer["presence"] or "", ("quiet", "?", "Sem notícia")))]
    body += text(f"Pode rodar: {', '.join(peer['grants']) or 'nada'}", inner)
    body += text(f"Endereço: {peer['address'] or 'sem endereço'}", inner)
    body += text(f"Respondeu: {'nunca' if seen is None else 'há ' + span(seen)}", inner)
    body += [*text(f"Id: {peer_id}", inner, "quiet"), []]
    given = {"peer": peer_id}
    buttons = [
        app.doing("node.diag", "Testar conexão", "accent", given),
        app.doing("node.submit", "Mandar tarefa", given=given),
        app.doing("node.grant", "Liberar tarefa", given=given),
        app.doing("node.revoke", "Revogar", "bad", given),
    ]
    return card(peer["name"], [*body, *flow(buttons, inner)], columns)


def short(value: str, columns: int) -> str:
    """Fim do texto digitado, que é onde está o cursor."""
    while width(value) > columns:
        value = value[1:]
    return cut(value, columns)
