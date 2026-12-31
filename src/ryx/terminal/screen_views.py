"""Cada seção da tela cheia do terminal, em linhas prontas. Quem navega e quem age é `screen`.

As mesmas regras da página: valor `None` não foi medido e aparece como "desconhecido"; seção que
falhou diz o motivo; nada aqui inventa número.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ryx.terminal.screen_bits import (
    ADAPTER,
    BRAIN,
    CHECK,
    JOB,
    PRESENCE,
    RECENT,
    SERVICE,
    TASK,
    TWO_COLUMNS,
    UNKNOWN,
    Data,
    ago,
    airy,
    beside,
    blank,
    brain_name,
    button,
    card,
    ends,
    flow,
    inside,
    look,
    number,
    plural,
    press,
    section,
    size,
    span,
    split,
    text,
)
from ryx.terminal.term import Line, Span, fill, wrap

if TYPE_CHECKING:
    from ryx.terminal.screen import Screen


CANNOT_TALK = ("CONFIGURATION_REQUIRED", "DISABLED")
PROFILE = {"personal": "Pessoal", "worker": "Trabalho", "dedicated": "Dedicado"}


# ---- palavras e números -------------------------------------------------------------------------


# ---- peças --------------------------------------------------------------------------------------


# ---- início -------------------------------------------------------------------------------------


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
