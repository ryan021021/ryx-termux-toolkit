"""Contas, sempre ligado, projetos e arquivos na tela do terminal. O `Service` é o da página.

Senha e chave não são digitadas aqui: a tela mostra o comando, que pergunta sem escrever no vidro.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ryx.dashboard.service import readings
from ryx.terminal.screen_bits import (
    SERVICE,
    UNKNOWN,
    Data,
    ago,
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
    text,
)
from ryx.terminal.term import Line, Span, cut, wrap

if TYPE_CHECKING:
    from ryx.terminal.screen import Screen

LEVEL = {"info": ("quiet", "·"), "aviso": ("warn", "!"), "grave": ("bad", "×")}
PROGRAM = {
    "AUTHENTICATED": ("ok", "✓", "Conta ligada"),
    "AUTHENTICATION_REQUIRED": ("warn", "!", "Falta entrar"),
    "NOT_VERIFIED": ("info", "·", "Instalado"),
    "UNAVAILABLE": ("quiet", "–", "Não instalado"),
}
MAX_SHOWN = 400  # linhas de um texto aberto no terminal


def _bar(part: float, columns: int) -> Line:
    """Quanto do teto já foi. Cheio vira aviso."""
    room = max(6, min(columns, 40))
    filled = min(room, round(room * max(0.0, part)))
    return [
        Span("━" * filled, "warn" if part >= 1 else "accent"),
        Span("━" * (room - filled), "limb"),
    ]


def _command(line: str, inner: int) -> list[Line]:
    return text(line, inner, "info")


# ---- contas -------------------------------------------------------------------------------------


def accounts(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    found = app.hub.get("accounts")

    def mine() -> list[Line]:
        assert found is not None  # noqa: S101 — `section` já tratou
        if not found["items"]:
            return text("Nenhuma conta ainda. Entre numa daqui de baixo.", inner, "quiet")
        lines: list[Line] = []
        for item in found["items"]:
            given = {"name": item["name"]}
            where = "neste aparelho" if item["local"] else item["service"]
            lines.append(ends([Span(item["name"], bold=True)], [Span(where, "quiet")], inner))
            lines += text(f"Modelo {item['model']}", inner, "quiet")
            lines.append(_bar(item["today"] / max(1, item["daily"]), inner))
            asked = f"{number(item['today'])} de {number(item['daily'])} perguntas hoje"
            lines += text(asked, inner, "quiet")

            def talk(brain: str = item["brain"]) -> None:
                app.chosen = brain
                app.go(app.talk_tab)

            lines += flow(
                [
                    button(f"talk:{item['name']}", "Conversar", talk, "accent"),
                    app.doing("accounts.use", "Modelo e limites", given=given),
                    app.doing("accounts.models", "Ver modelos", given=given),
                    app.doing("accounts.remove", "Sair", "bad", given),
                ],
                inner,
            )
            lines.append([])
        return lines[:-1]

    def more() -> list[Line]:
        assert found is not None  # noqa: S101
        rows: list[Line] = []
        for item in found["providers"]:
            verb = "login" if item["login"] else "connect"
            rows += [[Span(item["name"], bold=True)], *text(item["about"], inner, "quiet")]
            rows += [*_command(f"ryx accounts {verb} {item['id']} --apply --yes", inner), []]
        return rows[:-1]

    def programs() -> list[Line]:
        assert found is not None  # noqa: S101
        rows: list[Line] = []
        for item in found["programs"]:
            tone, sign, word = PROGRAM.get(item["state"], UNKNOWN)
            left = [Span(f"{sign} ", tone, bold=True), Span(item["name"], bold=True)]
            rows.append(ends(left, [Span(word.lower(), "quiet")], inner))
            if item["state"] == "AUTHENTICATION_REQUIRED" and item["login"]:
                rows += _command(item["login"], inner)
        return rows

    note = text("Rode o comando no Termux. A chave não aparece enquanto você cola.", inner)
    return [
        *card("Contas ligadas", section(found, inner, mine), columns),
        *card("Entrar em outra", [*note, [], *section(found, inner, more)], columns),
        *card("Programas de IA", section(found, inner, programs), columns),
    ]


# ---- sempre ligado ------------------------------------------------------------------------------


def _checks(app: Screen, inner: int) -> list[Line]:
    seen: dict[str, Data] = {}
    phone = app.state.get("phone") or {}
    for item in [*app.state["server"]["always"]["checks"], *(phone.get("checks") or [])]:
        seen.setdefault(item["name"], item)
    items = sorted(seen.values(), key=lambda item: bool(item["ok"]))
    good = sum(bool(item["ok"]) for item in items)
    lines = [*text(f"{good} de {len(items)} garantias de pé.", inner, bold=True), []]
    for item in items:
        mark = Span("✓ ", "ok", bold=True) if item["ok"] else Span("! ", "warn", bold=True)
        lines.append([mark, Span(cut(item["name"], inner - 2), bold=True)])
        rows = text(item["detail"], inner - 2, "quiet")
        rows += _command(item["how"], inner - 2) if item["how"] and not item["ok"] else []
        lines += [*([Span("  "), *row] for row in rows), []]
    buttons = [
        app.doing("server.always", "Ligar o que falta", "accent"),
        app.doing("server.nightly", "Backup de todo dia"),
        app.doing("store.auto", "Atualizar todo dia"),
    ]
    return [*lines, *flow(buttons, inner)]


def _guard(app: Screen, inner: int) -> list[Line]:
    guard = app.state["server"]["always"]["guard"]
    up = ("ok", "✓", "Guarda de pé") if guard["alive"] else ("warn", "!", "Guarda parada")
    lines = [look(up)]
    for name, part in (("24 horas", guard["day"]), ("7 dias", guard["week"])):
        said = f"{number(part['percent'], 1)}% no ar" if part else "sem medida ainda"
        lines.append(ends([Span(name, "quiet")], [Span(said, bold=True)], inner))
    for gap in list(reversed((guard["week"] or {}).get("gaps", [])))[:4]:
        said = f"Fora do ar por {span(gap['seconds'])}, {ago(gap['from'], app.now())}"
        lines += text(said, inner, "warn")
    return lines


def _events(app: Screen, inner: int) -> list[Line]:
    items = app.state["server"]["always"]["guard"]["events"]
    if not items:
        return text("Nada aconteceu desde que a guarda subiu.", inner, "quiet")
    lines: list[Line] = []
    for item in items[:40]:
        tone, sign = LEVEL.get(item["level"], ("quiet", "·"))
        rows = wrap(item["text"], inner - 2) or [""]
        lines += [[Span(f"{sign} " if n == 0 else "  ", tone), Span(x)] for n, x in enumerate(rows)]
        lines.append([Span(f"  {ago(item['at'], app.now())}", "quiet")])
    return lines


def always(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    server = app.state["server"]
    if server["status"] != "ok" or not server.get("always"):
        said = str(server.get("detail") or "Isto é medido no Termux do celular.")
        return card("Sempre ligado", text(said, inner, "quiet"), columns)
    return [
        *card("O que segura o servidor de pé", _checks(app, inner), columns),
        *card("Tempo no ar", _guard(app, inner), columns),
        *card("O que aconteceu", _events(app, inner), columns),
    ]


# ---- projetos -----------------------------------------------------------------------------------


def projects(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    found = app.hub.get("projects")

    def build() -> list[Line]:
        assert found is not None  # noqa: S101
        if not found["items"]:
            said = "Nenhum projeto no ar. Baixe um do Git, abaixo, ou publique uma pasta sua:"
            return [
                *text(said, inner),
                *_command("ryx projects deploy NOME PASTA --apply --yes", inner),
            ]
        lines: list[Line] = []
        for item in found["items"]:
            given = {"project": item["name"]}
            tone, sign, word = SERVICE.get(item["state"], UNKNOWN)
            left = [Span(f"{sign} ", tone, bold=True), Span(item["name"], bold=True)]
            lines.append(ends(left, [Span(word.lower(), "quiet")], inner))
            made = plural(item["versions"], "versão guardada", "versões guardadas")
            lines += text(f"{item['kind'] or 'sem versão'}, {made}", inner, "quiet")
            if item["url"] and item["state"] == "RUNNING":
                lines += _command(item["url"], inner)

            def log(service: str = item["service"]) -> None:
                app.open_log(service)

            buttons = [
                app.doing("projects.update", "Atualizar", "accent", given),
                button(f"log:{item['name']}", "Registro", log),
            ]
            if item["versions"] > 1:
                buttons.append(app.doing("projects.rollback", "Voltar uma", given=given))
            buttons.append(app.doing("projects.remove", "Tirar do ar", "bad", given))
            lines += [*flow(buttons, inner), []]
        return lines[:-1]

    def downloaded() -> list[Line]:
        assert found is not None  # noqa: S101
        lines: list[Line] = [*flow([app.doing("projects.get", "Baixar do Git", "accent")], inner)]
        for item in found["clones"]:
            given = {"clone": item["name"]}
            state = "publicado" if item["project"] else item["kind"] or "só arquivos"
            lines += [[], ends([Span(item["name"], bold=True)], [Span(state, "quiet")], inner)]
            if item["source"]:
                lines += text(f"de {item['source']}", inner, "quiet")
            buttons = [app.doing("projects.pull", "Buscar mudanças", given=given)]
            if item["kind"] and not item["project"]:
                buttons.insert(0, app.doing("projects.serve", "Pôr no ar", "accent", given))
            buttons.append(app.doing("projects.drop", "Apagar", "bad", given))
            lines += flow(buttons, inner)
        return lines

    return [
        *card("Seus projetos", section(found, inner, build), columns),
        *card("Baixados do Git", section(found, inner, downloaded), columns),
    ]


# ---- arquivos -----------------------------------------------------------------------------------


def _kind_size(item: Data) -> str:
    if item["kind"] == "pasta":
        return "pasta"
    count = item["size"] or 0
    if count < 1024:
        return f"{count} B"
    return size(count / 1048576) if count >= 1048576 else f"{number(count / 1024)} KB"


def files(app: Screen, columns: int, _room: int) -> list[Line]:
    inner = inside(columns)
    found, here = app.hub.get("files"), app.hub.get("folder")

    def go(shelf: str, path: str) -> Callable[[], None]:
        return lambda: app.open_folder(shelf, path)

    def shelves() -> list[Line]:
        assert found is not None  # noqa: S101
        return flow(
            [
                button(
                    f"shelf:{item['id']}",
                    item["title"],
                    go(item["id"], ""),
                    "accent" if item["id"] == app.where[0] else "text",
                )
                for item in found["shelves"]
            ],
            inner,
        )

    def folder() -> list[Line]:
        assert here is not None  # noqa: S101
        shelf, path = here["shelf"], here["path"]
        lines: list[Line] = []
        if path:
            up = go(shelf, path.rpartition("/")[0])
            lines += [
                press(
                    [Span("‹ ", "info"), Span(cut(readings.clean(path), inner - 2))],
                    inner,
                    "up",
                    up,
                ),
                [],
            ]
        for item in here["items"]:
            full = f"{path}/{item['name']}" if path else item["name"]
            is_folder = item["kind"] == "pasta"
            on = go(shelf, full) if is_folder else (lambda full=full: app.open_file(shelf, full))
            left = [
                Span("▸ " if is_folder else "  ", "info"),
                Span(readings.clean(item["name"]), bold=is_folder),
            ]
            right = [Span(_kind_size(item), "quiet")]
            lines += [press(ends(left, right, inner), inner, f"file:{full}", on), []]
        if here["more"]:
            lines += text("Tem mais do que cabe aqui.", inner, "quiet")
        return lines or text("Vazio.", inner, "quiet")

    def bin_() -> list[Line]:
        assert found is not None  # noqa: S101
        lines: list[Line] = []
        for item in found["trash"][:20]:

            def back(shelf: str = item["shelf"], ident: str = item["id"]) -> None:
                app.restore_file(shelf, ident)

            give = button(f"back:{item['id']}", "Devolver", back)
            lines += [ends([Span(item["path"])], [give], inner), []]
        if not lines:
            return text("Lixeira vazia.", inner, "quiet")
        return [*lines, [app.doing("files.empty", "Esvaziar a lixeira", "bad")]]

    return [
        *card("Arquivos", [*section(found, inner, shelves)], columns),
        *card("Nesta pasta", section(here, inner, folder), columns),
        *card("Lixeira", section(found, inner, bin_), columns),
    ]


def file_sheet(app: Screen, shelf: str, path: str, columns: int) -> list[Line]:
    inner = inside(columns)
    found = app.hub.get("file")
    name = readings.clean(path.rpartition("/")[2])

    def build() -> list[Line]:
        assert found is not None  # noqa: S101
        rows = [part for row in found["text"].split("\n") for part in (wrap(row, inner) or [""])]
        lines: list[Line] = [[Span(row)] for row in rows[:MAX_SHOWN]]
        if len(rows) > MAX_SHOWN:
            lines += [[], *text(f"Mostrando as primeiras {MAX_SHOWN} linhas.", inner, "quiet")]
        return lines or text("Arquivo vazio.", inner, "quiet")

    here = app.hub.get("folder") or {}
    buttons = []
    if here.get("writable"):
        buttons = [
            button("trash", "Pôr na lixeira", lambda: app.trash_file(shelf, path), "bad"),
        ]
    head = [*flow(buttons, inner), []] if buttons else []
    return card(name, [*head, *section(found, inner, build)], columns)


# ---- loja: conjuntos e atualização --------------------------------------------------------------


def shop_extras(app: Screen, found: Data, columns: int) -> list[Line]:
    inner = inside(columns)
    fresh = app.hub.get("updates")
    lines: list[Line] = []
    if fresh is not None and fresh["status"] == "ok" and fresh["items"]:
        count = plural(len(fresh["items"]), "atualização", "atualizações")
        names = ", ".join(item["name"] for item in fresh["items"][:12])
        body = [*text(names, inner, "quiet"), []]
        body += [[app.doing("store.update", "Atualizar tudo", "accent")]]
        lines += card(f"{count} para instalar", body, columns)
    kits: list[Line] = []
    for item in found["kits"]:
        missing = item["missing"]
        full = missing is not None and not missing
        up, serves = item["up"], item["serves"]
        have = Span("completo" if not serves else "no ar", "ok") if full and up == serves else None
        act, word = ("store.kit_up", "Pôr no ar") if serves else ("store.kit", "Instalar")
        go = have or app.doing(act, word, given={"kit": item["id"]})
        kits.append(ends([Span(item["name"], bold=True)], [go], inner))
        kits += [*text(", ".join(item["apps"]), inner, "quiet"), []]
    return [*lines, *(card("Conjuntos prontos", kits[:-1], columns) if kits else [])]


def personas(app: Screen, found: Data, columns: int) -> list[Line]:
    """Os bots que conversam com convidados."""
    inner = inside(columns)
    lines: list[Line] = []
    for item in found["items"]:
        given = {"name": item["name"]}
        state = Span("ligado", "ok") if item["enabled"] else Span("pausado", "quiet")
        lines.append(ends([Span(f"@{item['username']}", bold=True)], [state], inner))
        who = plural(len(item["guests"]), "convidado", "convidados")
        said = f"{item['style']}, {brain_name(item['brain'])}, {who}. "
        said += f"{number(item['today'])} de {number(item['daily'])} respostas hoje."
        lines += text(said, inner, "quiet")
        buttons = [
            app.doing("bot.invite", "Convidar", "accent", given),
            app.doing("bot.edit", "Mudar", given=given),
            app.doing("bot.drop", "Apagar", "bad", given),
        ]
        lines += [*flow(buttons, inner), []]
    if not lines:
        said = "Um bot só para conversar, com quem você convidar. Crie no @BotFather e rode aqui:"
        lines = [*text(said, inner), *_command("ryx bot add NOME --apply --yes", inner), []]
    return card("Bots de IA", lines[:-1], columns)
