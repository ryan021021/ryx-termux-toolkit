"""O computador que entrou num celular chega aos outros da mesma rede (ADR-0034).

O PC pede ao celular A; A apresenta o PC a cada par seu; B só aceita se, na tela dele, a pessoa deu
a A a permissão `apresentar`. Ninguém apresenta a si mesmo com outro nome: o cartão sai do registro
de A. Quem entra assim fica marcado com quem trouxe, e tirar A de B tira também quem A trouxe.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ryx.core.registry import Context
from ryx.core.text import printable
from ryx.network import access, fleet, joining, mesh_tasks, pairing, panel_app, ssh, wire
from ryx.network.errors import MeshError

MAX_OTHERS = 20
NEW, KNOWN, REFUSED = "NEW", "KNOWN", "REFUSED"
NOWHERE = {"host": "", "port": 0, "user": "", "hostkey": ""}


def card_of(peer_id: str, peer: Mapping[str, Any], calls_only: bool = False) -> str:
    """O cartão de um par, tirado do registro daqui."""
    fields = {"id": peer_id, "name": peer["name"], "key": peer["key"], **NOWHERE}
    where = peer.get("endpoint")
    if where and not calls_only:
        fields |= {"host": where["host"], "port": where["port"], "user": where["user"]}
        fields["hostkey"] = where["host_key"]
    return fleet.make_card(fields)


def handlers(
    ctx: Context, call: Callable[..., dict[str, Any]] = ssh.call
) -> dict[str, wire.Handler]:
    paths = ctx.paths

    def on_others(asker: str, peer: Mapping[str, Any], _body: object) -> dict[str, Any]:
        """Do PC para o celular A: apresenta o PC a todos os pares daqui e devolve os cartões."""
        if not mesh_tasks.may_run(paths, asker, mesh_tasks.PANEL):
            raise MeshError("painel não liberado para este par")
        card = card_of(asker, peer, calls_only=True)
        found = [
            (key, item)
            for key, item in sorted(pairing.load_peers(paths).items())
            if key != asker and item["state"] == "AUTHORIZED" and "endpoint" in item
        ][:MAX_OTHERS]

        def ask(pair: tuple[str, Mapping[str, Any]]) -> dict[str, Any]:
            key, item = pair
            answer: dict[str, Any] = {"name": item["name"], "card": "", "error": ""}
            try:
                reply = call(paths, key, "introduce", body={"card": card})
                if reply.get("ok"):
                    answer["card"] = card_of(key, item)
                else:
                    answer["error"] = printable(str(reply.get("error")), 200)
            except MeshError:
                answer["error"] = "não respondeu"
            return answer

        if not found:
            return {"others": []}
        with ThreadPoolExecutor(max_workers=len(found)) as pool:
            return {"others": list(pool.map(ask, found))}

    def on_introduce(sender: str, _peer: Mapping[str, Any], body: Mapping[str, Any]) -> Any:
        """Do celular A para o B: este aparelho pode abrir o painel daqui."""
        if not mesh_tasks.may_run(paths, sender, mesh_tasks.INTRODUCE):
            raise MeshError("trazer aparelhos não liberado para este par")
        if not isinstance(body["card"], str):
            raise MeshError("cartão inválido")
        guest = {**fleet.read_card(body["card"]), **NOWHERE}
        before = pairing.load_peers(paths).get(guest["id"])
        if before is not None and before["key"] == guest["key"]:
            if before["state"] == "AUTHORIZED":
                return {"state": KNOWN}  # o que a pessoa já decidiu aqui sobre ele não muda
            raise MeshError("este aparelho já foi tirado daqui; junte de novo na tela")
        plan = joining.plan(ctx, guest, can_enter=True)
        pairing.apply_pair(paths, paths.home, plan, access.forced_command(), via=sender)
        open_panel(ctx, guest["id"])
        ctx.logger.info("mesh: %s entrou, trazido por %s", plan.name, sender)
        return {"state": NEW}

    return {"others": on_others, "introduce": on_introduce}


def open_panel(ctx: Context, peer_id: str) -> None:
    """A permissão `painel` inteira: a liberação e o caminho até a porta."""
    mesh_tasks.grant(ctx.paths, peer_id, mesh_tasks.PANEL)
    pairing.reach_panel(ctx.paths, ctx.paths.home, peer_id, panel_app.key(ctx.paths)[0])


def bring(
    ctx: Context, through: str, call: mesh_tasks.Caller = mesh_tasks.contact
) -> list[dict[str, str]]:
    """No PC: pede ao celular `through` os outros da rede dele e registra quem aceitou."""
    reply = call(ctx.paths, through, "others")
    if not reply.get("ok"):
        raise MeshError(printable(str(reply.get("error")), 200))
    result = reply.get("result")
    rows = result.get("others") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        raise MeshError("o celular respondeu algo que não entendi; atualize o Kraken nele")
    said = []
    for row in rows[:MAX_OTHERS]:
        if not isinstance(row, dict) or not isinstance(row.get("card"), str):
            continue
        name = printable(str(row.get("name")), 40)
        if not row["card"]:
            detail = printable(str(row.get("error")), 200)
            said.append({"name": name, "state": REFUSED, "detail": detail})
            continue
        try:
            said.append({"name": name, "detail": "", "state": _take(ctx, row["card"], through)})
        except MeshError as exc:
            said.append({"name": name, "state": REFUSED, "detail": printable(str(exc), 200)})
    return said


def _take(ctx: Context, card: str, through: str) -> str:
    found = fleet.read_card(card)
    if not pairing.nearby(found["host"]):
        raise MeshError("o endereço dele não é da sua rede")
    before = pairing.load_peers(ctx.paths).get(found["id"])
    if before is not None and before["state"] == "AUTHORIZED":
        return KNOWN
    if before is not None:
        raise MeshError("você já tirou este aparelho daqui")
    plan = joining.plan(ctx, found, can_enter=False)
    pairing.apply_pair(ctx.paths, ctx.paths.home, plan, None, calls_only=True, via=through)
    return NEW
