"""As folhas de detalhe: serviço, tarefa e aparelho."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ryx.terminal.screen_bits import (
    PRESENCE,
    SERVICE,
    TASK,
    UNKNOWN,
    button,
    card,
    clock,
    flow,
    inside,
    look,
    span,
    text,
)
from ryx.terminal.term import Line, Span

if TYPE_CHECKING:
    from ryx.terminal.screen import Screen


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
