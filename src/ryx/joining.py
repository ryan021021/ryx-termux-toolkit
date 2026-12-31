"""Juntar dois aparelhos por código (ADR-0033): o que o painel e o terminal têm em comum.

`invite` cuida do código e da conversa; aqui ficam o cartão deste aparelho, o registro do outro nos
dois lados, o SSH de pé e a prova de que um chega no outro.
"""

from __future__ import annotations

import os
import shutil
import socket
import threading
import time
from collections.abc import Callable
from typing import Any

from ryx import fleet, invite, mesh, mesh_tasks, phones
from ryx.mesh import MeshError
from ryx.modules import UserError, server
from ryx.registry import Context

IDLE, JOINING, JOINED, FAILED = "IDLE", "JOINING", "JOINED", "FAILED"
TEST_S = 40  # o outro ainda pode estar ligando o SSH
HEARD_S = 30  # o outro pergunta a cada segundo e meio
LIVE = (invite.WAITING, invite.ASKED)


def source_to(host: str) -> str | None:
    """O endereço com que este aparelho chega no outro: vale no Wi-Fi, no roteador e na VPN."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((host, 9))  # UDP só escolhe a rota: nenhum pacote sai
            return str(sock.getsockname()[0])
    except OSError:
        return None


def receives(ctx: Context) -> bool:
    """Dá para entrar aqui? No Termux o SSH é ligado depois do sim; fora dele, já tem que estar."""
    if os.name == "nt" or shutil.which("sshd") is None:
        return False
    return ctx.platform.is_termux or server.port_open(ctx.config.get("server", "ssh_port"))


def own_card(ctx: Context, host: str | None) -> str:
    """Cartão deste aparelho. Sem servidor SSH ele vai sem endereço: este só chama o outro."""
    from ryx.modules import node

    identity = mesh.load_identity(ctx.paths) or mesh.create_identity(ctx.paths)
    name = phones.slug(phones.look(ctx.platform)) if ctx.platform.is_termux else "computador"
    fields: dict[str, Any] = {"id": identity.node_id, "name": name, "key": identity.key.line}
    fields |= {"host": "", "port": 0, "user": "", "hostkey": ""}
    key, user = node.host_key(ctx), server.login_name()
    if host and key and user and receives(ctx):
        where = mesh.make_endpoint(host, ctx.config.get("server", "ssh_port"), user, key.line)
        fields |= {"host": host, "port": where.port, "user": user, "hostkey": key.line}
    return fleet.make_card(fields)


def _plan(ctx: Context, found: dict[str, Any], mine: dict[str, Any]) -> mesh.PairPlan:
    where = invite.endpoint(found)
    if where is None and not mine["host"]:
        raise MeshError("nenhum dos dois recebe visitas: falta o SSH; instale o openssh num deles")
    taken = {
        peer["name"]
        for peer_id, peer in mesh.load_peers(ctx.paths).items()
        if peer_id != found["id"] and peer["state"] == "AUTHORIZED"
    }
    name, number = found["name"], 2
    while name in taken:  # dois celulares do mesmo modelo
        name, number = f"{found['name'][:28]}-{number}", number + 1
    print_of = mesh.parse_public_key(found["key"]).fingerprint
    return mesh.plan_pair(ctx.paths, found["id"], name, found["key"], print_of, where)


def accept(ctx: Context, found: dict[str, Any], mine: dict[str, Any]) -> None:
    """Registra o outro. Chave já revogada volta: a pessoa acabou de aprovar com o código."""
    plan, enters = _plan(ctx, found, mine), bool(mine["host"])
    command = mesh.forced_command() if enters else None
    mesh.apply_pair(
        ctx.paths, ctx.paths.home, plan, command, accept_revoked=True, calls_only=not enters
    )
    ctx.logger.info("mesh: %s entrou por código", plan.name)


def settle(
    ctx: Context, found: dict[str, Any], mine: dict[str, Any], sleep: Any = time.sleep
) -> str:
    """Liga o SSH daqui e chama o outro. Devolve o que não deu certo, ou vazio."""
    problem = ""
    if mine["host"] and ctx.platform.is_termux:
        try:
            server.receive(ctx)
        except (UserError, OSError) as exc:
            problem = f"o SSH daqui não ligou: {exc}"
    if not found["host"]:
        return problem  # só ele chama; não há o que testar daqui
    end = time.monotonic() + TEST_S
    while True:
        try:
            reply = mesh_tasks.contact(ctx.paths, found["id"], "ping")
            if reply.get("ok") is True:
                return problem
            last = str(reply.get("error"))
        except MeshError as exc:
            last = str(exc)
        if time.monotonic() > end:
            return problem or f"juntou, mas ele ainda não respondeu: {last}"
        sleep(2)


class Joining:
    """Uma entrada por vez neste aparelho, para mostrar ou para digitar o código."""

    def __init__(self, ctx: Context, loopback: bool = False) -> None:
        self.ctx, self._loopback = ctx, loopback
        self._lock = threading.Lock()
        self._invite: invite.Invite | None = None
        self._mine: dict[str, Any] = {}
        self._now: dict[str, Any] = {"state": IDLE}
        self._stop = threading.Event()

    def _busy(self) -> bool:
        return self._now["state"] == JOINING

    def show(self, host: str | None = None) -> dict[str, Any]:
        with self._lock:
            if self._busy():
                raise MeshError("este aparelho está entrando em outra rede agora")
            if host is None:
                host, mobile_only = server.network()
                if host is None or mobile_only:
                    raise MeshError("ligue o Wi-Fi: pelos dados móveis nenhum aparelho chega aqui")
            if not (mesh.nearby(host) or self._loopback):
                raise MeshError("esse endereço não é da sua rede; entre no mesmo Wi-Fi")
            card = own_card(self.ctx, host)
            self._mine = fleet.read_card(card)
            if self._invite is not None:
                self._invite.close()
            self._now = {"state": IDLE}
            self._invite = invite.Invite(card, host, self._welcome, self._look)
        return self.state()

    def _look(self, found: dict[str, Any]) -> None:
        _plan(self.ctx, found, self._mine)

    def _welcome(self, found: dict[str, Any]) -> None:
        accept(self.ctx, found, self._mine)

    def answer(self, word: str) -> dict[str, Any]:
        with self._lock:
            now = self._invite
            if now is None:
                raise MeshError("não há convite aberto neste aparelho")
            if word == "close":
                now.close()
            elif word in ("yes", "no"):
                now.answer(word == "yes")
                if word == "yes" and now.guest is not None:
                    self._begin(now, now.guest, self._mine)
            else:
                raise MeshError("resposta inválida")
        return self.state()

    def _begin(self, shown: invite.Invite, found: dict[str, Any], mine: dict[str, Any]) -> None:
        self._now = {"state": JOINING, "name": found["name"], "detail": ""}

        def work() -> None:
            if shown.heard.wait(HEARD_S):
                self._finish(found, mine)
                return
            detail = "ele não voltou para buscar a resposta; tire-o da rede e tente de novo"
            self._now = {"state": JOINED, "name": found["name"], "detail": detail}

        self._run(work)

    def _finish(self, found: dict[str, Any], mine: dict[str, Any]) -> None:
        detail = settle(self.ctx, found, mine)
        self._now = {"state": JOINED, "name": found["name"], "detail": detail}

    def _run(self, work: Callable[[], None]) -> None:
        def guarded() -> None:
            try:
                work()
            except (MeshError, UserError, OSError) as exc:
                self._now = {"state": FAILED, "detail": str(exc)}
            except Exception as exc:
                self.ctx.logger.error("mesh: entrada falhou (%s)", type(exc).__name__)
                self._now = {"state": FAILED, "detail": "erro interno"}

        threading.Thread(target=guarded, daemon=True).start()

    def enter(self, code: str) -> dict[str, Any]:
        there, _port, _secret = invite.read_code(code, self._loopback)
        with self._lock:
            if self._busy():
                raise MeshError("este aparelho já está entrando numa rede")
            if self._invite is not None:
                self._invite.close()
                self._invite = None
            card = own_card(self.ctx, source_to(there))
            mine = fleet.read_card(card)
            self._now = {"state": JOINING, "name": None, "detail": ""}
            self._stop.clear()

        def work() -> None:
            found = invite.enter(
                code, card, lambda other: accept(self.ctx, other, mine),
                stop=self._stop.is_set, loopback=self._loopback,
            )  # fmt: skip
            self._now = {"state": JOINING, "name": found["name"], "detail": ""}
            self._finish(found, mine)

        self._run(work)
        return self.state()

    def close(self) -> None:
        self._stop.set()
        if self._invite is not None:
            self._invite.close(HEARD_S)

    def state(self) -> dict[str, Any]:
        base = {"code": None, "name": None, "from": None, "seconds": None, "detail": ""}
        now, shown = dict(self._now), self._invite
        if shown is not None and now["state"] == IDLE:
            now = shown.view()
            now["returning"] = now["state"] == invite.ASKED and self._returning(shown)
        return {**base, "returning": False, **now}

    def _returning(self, shown: invite.Invite) -> bool:
        """Este aparelho já foi tirado da rede antes? A pessoa precisa saber para decidir."""
        if shown.guest is None:
            return False
        key = mesh.parse_public_key(shown.guest["key"]).line
        return any(
            key in peer.get("revoked_keys", [])
            or (peer["state"] == "REVOKED" and peer["key"] == key)
            for peer in mesh.load_peers(self.ctx.paths).values()
        )
