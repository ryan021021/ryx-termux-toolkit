"""Loja, Agentes e Bots na tela cheia do terminal. As mesmas ações e o mesmo `Service` da página."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ryx.terminal import screen_more as more
from ryx.terminal.screen_views import (
    SERVICE,
    UNKNOWN,
    Data,
    ago,
    airy,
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
    text,
)
from ryx.terminal.term import Line, Span, cut, wrap

if TYPE_CHECKING:
    from ryx.terminal.screen import Screen

EVENT = {  # curto; `agents.EVENTS` explica por extenso
    "bateria": "quando a bateria baixar",
    "calor": "quando esquentar",
    "disco": "quando faltar disco",
    "memoria": "quando faltar memória",
    "servico": "quando um serviço cair",
}
OK, OFF = ("ok", "✓", "Instalado"), ("quiet", "–", "Não instalado")


def _every(item: Data) -> str:
    if item["event"]:
        return EVENT.get(item["event"], item["event"])
    if item["at"]:
        return f"todo dia às {item['at']}"
    minutes = item["every"]
    if minutes == 1440:
        return "todo dia"
    if minutes % 1440 == 0:
        return f"a cada {plural(minutes // 1440, 'dia', 'dias')}"
    if minutes == 60:
        return "de hora em hora"
    if minutes % 60 == 0:
        return f"a cada {minutes // 60} horas"
    return f"a cada {minutes} min"


# ---- loja ---------------------------------------------------------------------------------------


def shop(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    found = app.hub.get("shop")
    lines = card("Loja", [app.field("shop", "buscar app ou pacote", inner)], columns)
    if found is None or found["status"] != "ok":
        return [*lines, *card("Vitrine", section(found, inner, list), columns)]
    words = app.texts.get("shop", "").casefold().split()
    items = [
        item
        for item in found["items"]
        if all(
            w in f"{item['name']} {item['id']} {item['about']} {item['group']}".casefold()
            for w in words
        )
    ]
    if not found["ready"]:
        lines += card("Só a vitrine", text("Instalar funciona no Termux.", inner, "warn"), columns)
    if not words:
        lines += more.shop_extras(app, found, columns)
    mine = [item for item in items if item["installed"]]
    groups = [("Neste aparelho", mine)] if mine else []
    for name in dict.fromkeys(item["group"] for item in items):
        rest = [item for item in items if item["group"] == name and not item["installed"]]
        groups += [(name, rest)] if rest else []
    for name, group in groups:
        body: list[Line] = []
        for item in group:
            app_id = item["id"]

            def show(app_id: str = app_id) -> None:
                app.open(app_id, lambda at: app_sheet(app, app_id, at))

            up = item["service"] == "RUNNING"
            size = "no ar" if up else "instalado" if item["installed"] else f"{item['mb']} MB"
            right = [Span(f"{size} ", "ok" if up else "quiet"), Span("›", "info")]
            row = ends([Span(item["name"], bold=True)], right, inner)
            body.append(press(row, inner, f"app:{app_id}", show))
            about = [Span(cut(item["about"], inner), "quiet")]
            body += [press(about, inner, f"app:{app_id}", show), []]
        lines += card(name, body[:-1], columns)
    if not items:
        lines += card("Vitrine", text("Nada na vitrine com esse nome.", inner, "quiet"), columns)
    if words:
        lines += card("Todos os pacotes do Termux", _packages(app, inner), columns)
    return lines


def _packages(app: Screen, inner: int) -> list[Line]:
    wanted = app.texts.get("shop", "").strip()
    found = app.hub.get("packages")
    if found is None or found.get("asked") != wanted:
        return [[button("shop:all", "Procurar em todos", app.search_shop, "accent")]]

    def build() -> list[Line]:
        rows: list[Line] = []
        for item in found["items"]:
            state = Span("instalado", "ok") if item["installed"] else None
            go = state or app.doing("store.install", "Instalar", given={"app": item["id"]})
            rows += [ends([Span(item["id"], bold=True)], [go], inner)]
            rows += [[Span(cut(item["about"], inner), "quiet")], []]
        return rows[:-1] or text("Nenhum pacote com esse nome.", inner, "quiet")

    return section(found, inner, build)


def app_sheet(app: Screen, app_id: str, columns: int) -> list[Line]:
    inner = inside(columns)
    items = [x for x in (app.hub.get("shop") or {}).get("items", []) if x["id"] == app_id]
    if not items:
        return card(app_id, text("Esse app não está na lista agora.", inner), columns)
    item, given = items[0], {"app": app_id}
    body = text(item["about"], inner)
    state = item["service"]
    if state:
        body.append(look(SERVICE.get(state, UNKNOWN)))
    elif item["installed"] is None:
        body.append(look(UNKNOWN))
    else:
        body.append(look(OK if item["installed"] else OFF, f", ocupa {item['mb']} MB"))
    if item["note"]:
        body += text(item["note"], inner, "quiet")
    if item["url"] and state == "RUNNING":
        body += [[Span("Abre em ", "quiet"), Span(item["url"], "info")]]
    if item["start"] and item["installed"]:
        body += [[Span("No terminal: ", "quiet"), Span(item["start"], "info")]]
    buttons = []
    if not item["installed"]:
        buttons.append(app.doing("store.install", "Instalar", "accent", given))
    elif item["url"] and state != "RUNNING":
        buttons.append(app.doing("store.serve", "Pôr no ar", "accent", given))
    if state:
        buttons.append(button("app:log", "Ver registro", lambda: app.open_log(app_id)))
    elif item["installed"]:
        buttons.append(app.doing("store.remove", "Desinstalar", "bad", given))
    return card(item["name"], [*body, [], *flow(buttons, inner)], columns)


# ---- agentes ------------------------------------------------------------------------------------


def _said(entry: Data, inner: int, limit: int | None = None) -> list[Line]:
    rows = [
        part
        for row in str(entry.get("text", "")).split("\n")
        if not row.lstrip().startswith("```")
        for part in (wrap(row, inner - 2) or [""])
    ]
    more = limit is not None and len(rows) > limit
    bar = Span("▌ ", "accent" if entry.get("ok") else "bad")
    lines = [[bar, Span(row)] for row in rows[:limit]]
    return [*lines, [bar, Span("…", "quiet")]] if more else lines


def crew(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    found = app.hub.get("crew")

    def mine() -> list[Line]:
        assert found is not None  # noqa: S101 — `section` já tratou
        make = app.doing("agents.create", "Criar do meu jeito", "accent")
        if not found["items"]:
            said = "Nenhum agente ainda. Escolha um pronto aqui embaixo, ou crie o seu."
            return [*text(said, inner), [], [make]]
        up = found["service"] == "RUNNING"
        lines = (
            [look(("ok", "✓", "No ar neste celular"))]
            if up
            else [
                *text("Criados, mas ninguém está de pé para rodar na hora marcada.", inner, "warn"),
                [app.doing("agents.serve", "Pôr no ar", "accent")],
            ]
        )
        for item in found["items"]:
            name = item["name"]

            def show(name: str = name) -> None:
                app.open(name, lambda at: agent_sheet(app, name, at))

            state = "ligado" if item["enabled"] else "pausado"
            right = [Span(f"{state} ", "ok" if item["enabled"] else "quiet"), Span("›", "info")]
            when = f"{brain_name(item['brain'])}, {_every(item)}"
            row = ends([Span(name, bold=True)], right, inner)
            lines += [[], press(row, inner, f"agent:{name}", show)]
            lines.append(press([Span(when, "quiet")], inner, f"agent:{name}", show))
            if item["history"]:
                lines += _said(item["history"][0], inner, 3)
        return [*lines, [], [make]]

    def ready() -> list[Line]:
        assert found is not None  # noqa: S101
        rows: list[Line] = []
        for item in found["templates"]:
            key = item["id"]

            def make(key: str = key) -> None:
                app.open_action("agents.create", {"template": key, "name": key})

            row = ends([Span(item["name"], bold=True)], [Span("criar ›", "info")], inner)
            rows.append(press(row, inner, f"model:{key}", make))
            rows += [
                press([Span(part, "quiet")], inner, f"model:{key}", make)
                for part in wrap(item["about"], inner)
            ]
            rows.append([])
        return rows[:-1]

    def tools() -> list[Line]:
        assert found is not None  # noqa: S101
        rows = []
        for item in sorted(found["tools"], key=lambda one: not one["found"]):
            tone, sign, _word = OK if item["found"] else OFF
            left = [Span(f"{sign} ", tone, bold=True), Span(item["name"], bold=True)]
            rows += [ends(left, [Span(item["command"], "quiet")], inner)]
            if not item["found"]:
                rows += [[Span("  "), *row] for row in text(item["install"], inner - 2, "quiet")]
        return rows

    return [
        *card("Seus agentes", section(found, inner, mine), columns),
        *card("Comece por um pronto", section(found, inner, ready), columns),
        *card("Programas de IA", section(found, inner, tools), columns),
    ]


def agent_sheet(app: Screen, name: str, columns: int) -> list[Line]:
    inner = inside(columns)
    items = [x for x in (app.hub.get("crew") or {}).get("items", []) if x["name"] == name]
    if not items:
        return card(name, text("Esse agente não está mais na lista.", inner), columns)
    item, given = items[0], {"name": name}
    kind = ("ok", "✓", "Ligado") if item["enabled"] else ("quiet", "–", "Pausado")
    said = f"{brain_name(item['brain'])}, {_every(item)}. "
    said += f"{number(item['today'])} de {number(item['daily'])} rodadas hoje."
    if item["next_run"] and (app.hub.get("crew") or {}).get("service") == "RUNNING":
        said += f" Próxima {ago(item['next_run'], app.now())}."
    turn = ("agents.pause", "Pausar") if item["enabled"] else ("agents.resume", "Voltar a rodar")
    buttons = [
        app.doing("agents.once", "Rodar agora", "accent", given),
        app.doing("agents.edit", "Mudar", given=given),
        app.doing(*turn, given=given),
        app.doing("agents.remove", "Apagar", "bad", given),
    ]
    body = [look(kind), *text(said, inner, "quiet"), [], *flow(buttons, inner), []]
    body += [[Span("Pedido", bold=True)], *text(item["task"], inner, "quiet")]
    lines = card(name, body, columns)
    for entry in item["history"]:
        when = ago(entry.get("at"), app.now())
        lines += card(when, _said(entry, inner), columns)
    if not item["history"]:
        lines += card("Respostas", text("Ainda não rodou.", inner, "quiet"), columns)
    return lines


# ---- bots ---------------------------------------------------------------------------------------


def bots(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    found = app.hub.get("bots")

    def step(done: bool, title: str, note: str, *more: Span) -> list[Line]:
        mark = Span("✓ " if done else "○ ", "ok" if done else "quiet", bold=True)
        rows = [[mark, Span(title, bold=True)]]
        rows += [[Span("  "), *row] for row in text(note, inner - 2, "quiet")]
        rows += [[Span("  "), *row] for row in flow(list(more), inner - 2)] if more else []
        return [*rows, []]

    def telegram() -> list[Line]:
        assert found is not None  # noqa: S101
        ready, up, brain = found["configured"], found["service"] == "RUNNING", found["brain"]
        how = "Crie o bot com o @BotFather e rode aqui:"
        setup = () if ready else (Span("ryx bot setup --apply --yes", "info"),)
        serve = () if up or not ready else (app.doing("bot.serve", "Pôr no ar", "accent"),)
        choose = [app.doing("bot.brain", "Trocar a IA" if brain else "Escolher a IA")]
        choose += [app.doing("bot.off", "Tirar a IA", "bad")] if brain else []
        who = f"{brain_name(brain)} responde, até {found['daily']} por dia." if brain else ""
        note = "Volta sozinho se cair." if up else "Responde mesmo com o computador desligado."
        return [
            *step(ready, "Ligar ao Telegram", "Token guardado aqui." if ready else how, *setup),
            *step(up, "Pôr no ar", note, *serve),
            *step(bool(brain), "Dar uma IA a ele", who or "Sem IA, só entende comandos.", *choose),
        ][:-1]

    def grok() -> list[Line]:
        assert found is not None  # noqa: S101
        data = found["grok"]
        if data is None:
            said = "Desligado, até você pôr a sua chave da xAI, que cobra por uso."
            return [*text(said, inner), [Span("ryx ai grok-set --apply --yes", "info")]]

        def go() -> None:
            app.chosen = "grok"
            app.go(app.talk_tab)

        used = f"{number(data['today'])} de {number(data['daily'])} perguntas hoje"
        rows = [*text(used, inner, bold=True), *text(f"Modelo {data['model']}", inner, "quiet")]
        return [*rows, [], [button("grok:talk", "Conversar com o Grok", go, "accent")]]

    return [
        *card("Controle do servidor", section(found, inner, telegram), columns),
        *(more.personas(app, found, columns) if found and found["status"] == "ok" else []),
        *card("Grok", section(found, inner, grok), columns),
    ]


def doors(app: Screen, columns: int, go: Callable[[str], None]) -> list[Line]:
    """Atalhos da abertura, com a contagem de agora."""
    hub = app.state.get("hub", {})
    if hub.get("status") != "ok":
        return []
    team = f"{hub['agents_on']} de {hub['agents']} ligados" if hub["agents"] else "crie o primeiro"
    rows = [
        ("Contas", plural(hub["accounts"], "ligada", "ligadas") if hub["accounts"] else "entre"),
        ("Agentes", team),
        ("Bots", "Telegram configurado" if hub["bot"] else "ligue ao Telegram"),
        ("Loja", f"{hub['apps']} apps"),
    ]
    inner = inside(columns)
    lines = []
    for name, note in rows:
        row = ends([Span(name, bold=True)], [Span(f"{note} ", "quiet"), Span("›", "info")], inner)
        lines.append(press(row, inner, f"door:{name}", lambda name=name: go(name)))
    return [*card("Mais neste servidor", airy(lines, inner), columns)]
