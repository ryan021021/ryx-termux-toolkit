"""Servidor sempre ligado (ADR-0024): confere peça por peça o que o faz voltar sozinho e arruma.

Só diz OK para o que foi medido. O Android não conta a um app se ele está fora da economia
de bateria: isso sai como aviso, com o que fazer.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess  # noqa: S404
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ryx.ai import agents, bot, personas
from ryx.ai.telegram import Telegram
from ryx.core.outcome import OK, WARN, Check, UserError
from ryx.core.permissions import inside
from ryx.core.platform import run_status
from ryx.core.registry import Context
from ryx.host import boot, guard, processes, projects, services, upkeep
from ryx.modules import server
from ryx.modules.shell import write_atomic
from ryx.network import fleet, panel_app
from ryx.network.mesh import MeshError
from ryx.shop import store
from ryx.work import journal
from ryx.work.facts import measure_facts

BOOT_APP = "com.termux.boot"
APP_TTL_S = 600
CMD = "/system/bin/cmd"  # num serviço o PATH pode não ter a pasta do sistema


@dataclass(frozen=True)
class Own:
    """Um serviço do ryx que precisa ficar de pé, e o comando dele."""

    name: str
    title: str
    command: tuple[str, ...]


def wanted(ctx: Context) -> list[Own]:
    """A guarda e o painel sempre; bots e agentes só se a pessoa tiver algum."""
    found = [
        Own(guard.SERVICE, "guarda do servidor", ("server", "guard")),
        Own(panel_app.SERVICE, "painel", ("panel", "--app")),
    ]
    with contextlib.suppress(UserError, OSError, RuntimeError):
        if agents.load(ctx.paths):
            found.append(Own(agents.SERVICE, "agentes", ("agents", "run")))
    with contextlib.suppress(UserError, OSError, RuntimeError):
        if bot.load(ctx.paths) is not None or personas.load(ctx.paths):
            found.append(Own("bot", "bots do Telegram", ("bot", "run")))
    return found


def boot_app(status: services.Status = run_status) -> bool | None:
    """O app Termux:Boot está instalado? None se o Android não respondeu.

    A pergunta traz junto o próprio Termux: se nem ele aparece, a lista não serve de prova.
    """
    tool = CMD if os.path.exists(CMD) else "cmd"
    found = status([tool, "package", "list", "packages", "com.termux"])
    if found is None or found[0] != 0:
        return None
    names = {line.strip().removeprefix("package:") for line in found[1].splitlines()}
    return BOOT_APP in names if "com.termux" in names else None


_app_seen: tuple[float, bool | None] | None = None


def boot_app_cached() -> bool | None:
    """Para o painel, que pergunta a toda hora: cada consulta abre um processo."""
    global _app_seen
    now = time.monotonic()
    if _app_seen is None or now - _app_seen[0] > APP_TTL_S:
        _app_seen = (now, boot_app())
    return _app_seen[1]


def _boot_check(ctx: Context, app: bool | None) -> Check:
    name = "volta quando o celular liga"
    starter = boot.starter(ctx.paths.home)
    if starter is None:
        return Check(
            name,
            WARN,
            "nada liga o servidor junto com o aparelho",
            "ryx server always --apply --yes",
        )
    if app is False:
        return Check(
            name,
            WARN,
            "o script existe, mas falta o app Termux:Boot",
            "instale o Termux:Boot da mesma loja do Termux e abra uma vez",
        )
    if app is None:
        return Check(
            name,
            WARN,
            f"{starter.name} liga o servidor; não deu para ver o Termux:Boot",
            "confira se o app Termux:Boot está instalado",
        )
    return Check(name, OK, f"Termux:Boot instalado, e {starter.name} liga os serviços")


def checks(ctx: Context, unit: services.Runit, app: bool | None) -> list[Check]:
    if not unit.installed:
        return [Check("supervisor", WARN, "falta o termux-services", "pkg install termux-services")]
    items = {item.name: item for item in unit.list()}
    up = unit.supervising()
    found = [
        Check("supervisor", OK, "de pé; religa o programa que cair")
        if up
        else Check(
            "supervisor",
            WARN,
            "parado, ou ainda sem serviço para cuidar",
            "ryx server always --apply --yes",
        ),
        _boot_check(ctx, app),
    ]
    for own in wanted(ctx):
        item = items.get(own.name)
        if item is None:
            problem = "ainda não é um serviço"
        elif not unit.managed(own.name):
            problem = "há um serviço com esse nome que não é do ryx"
        elif item.state != services.RUNNING:
            problem = server.STATE_TEXT[item.state]
        elif not item.enabled:
            problem = "no ar, mas não volta depois de reiniciar"
        else:
            found.append(Check(own.title, OK, "no ar, e volta sozinho"))
            continue
        found.append(Check(own.title, WARN, problem, "ryx server always --apply --yes"))
    own_names = {own.name for own in wanted(ctx)}
    for item in items.values():
        if item.name not in own_names and item.state == services.RUNNING and not item.enabled:
            found.append(
                Check(
                    item.name,
                    WARN,
                    "no ar, mas não volta depois de reiniciar",
                    f"ryx server enable {item.name} --apply --yes",
                )
            )
    found.append(
        Check(
            "economia de bateria",
            WARN,
            "o Android não deixa medir; confira uma vez à mão",
            server.battery_tip(),
        )
    )
    return found


def fix(ctx: Context, status: services.Status = run_status) -> None:
    """Faz o que falta. Quem chama já conferiu a permissão da pessoa."""
    unit = server.runit(ctx, status)
    unit.require()
    if boot.starter(ctx.paths.home) is None:
        path = boot.boot_file(ctx.paths.home, boot.SERVER)
        if boot.inspect(ctx.paths.home, boot.SERVER) == boot.FOREIGN:
            ctx.out(f"{path} {boot.FOREIGN}; não mexi nele")
        elif not inside(ctx.paths.home, path):
            ctx.out(f"{path} aponta para fora do HOME; não gravei ali")
        else:
            write_atomic(path, boot.render_server(str(unit.prefix)))
            path.chmod(0o700)
            ctx.out(f"{path}: gravado; liga o servidor junto com o aparelho")
    if shutil.which("termux-wake-lock") and status(["termux-wake-lock"]) is not None:
        ctx.out("pedi ao Android para manter o processador acordado")
    for own in wanted(ctx):
        try:
            server.host(
                ctx, own.name, server.own_command(*own.command), ctx.paths.home, True, True, []
            )
        except UserError as exc:  # um que não sobe não impede os outros
            ctx.out(f"{own.name}: {exc}")


# ---- a guarda -----------------------------------------------------------------------------------


def probe(ctx: Context, name: str, unit: services.Runit) -> str | None:
    """Pergunta ao programa se ele responde. Só para serviço do ryx cuja porta ele conhece."""
    from ryx.modules.store import healthy

    if not unit.managed(name):
        return None
    if name == panel_app.SERVICE:
        saved = panel_app.load(ctx.paths)
        return None if saved is None or server.port_open(saved[0]) else f"porta {saved[0]}"
    if name.startswith(projects.PREFIX):
        for item in projects.overview(ctx.paths):
            if item["service"] == name and item["web"] and not server.port_open(item["port"]):
                return f"porta {item['port']}"
        return None
    app = store.by_service(name)
    if app is None:
        return None
    app = store.here(app, store.ports(ctx.paths))
    return None if healthy(app, 0) else f"porta {app.web.port if app.web else 0}"


def eyes(ctx: Context) -> guard.Eyes:
    unit = server.runit(ctx)
    unit.require()
    profile = ctx.config.get("worker", "profile")

    def measure() -> tuple[Any, int | None]:
        found = measure_facts(ctx.platform.is_termux, profile, ctx.paths.state_dir, 0)
        return found, server.load_percent()

    def tell(text: str) -> bool:
        saved = bot.load(ctx.paths)  # relido: o bot pode ser configurado depois
        if saved is None:
            return False
        Telegram(saved["token"]).send(saved["owner"], f"Servidor\n\n{text}")
        return True

    telling: list[threading.Thread] = []

    def moved(now: float) -> None:
        """Em outra linha: um par desligado não pode segurar a guarda."""
        if telling and telling[0].is_alive():
            return

        def tell_peers() -> None:
            try:
                address, _mobile = server.network()
                fleet.announce(ctx.paths, address, ctx.config.get("server", "ssh_port"), now)
            except (UserError, MeshError, OSError) as exc:
                ctx.logger.warning("mesh: não avisei o endereço novo (%s)", type(exc).__name__)

        telling[:] = [threading.Thread(target=tell_peers, daemon=True)]
        telling[0].start()

    started: list[subprocess.Popen[bytes]] = []

    def update() -> None:
        """Em outra sessão: a guarda pode reiniciar sem cortar o apt no meio."""
        started[:] = [child for child in started if child.poll() is None]
        if not started:
            command = server.own_command("store", "update", "--apply", "--yes")
            started.append(
                subprocess.Popen(  # noqa: S603 — comando escrito aqui
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            )

    return guard.Eyes(
        services=unit.list,
        heavy=lambda: processes.heaviest(processes.read() or [], unit.pids()),
        revive=lambda name: unit.act(name, "restart"),
        probe=lambda name: probe(ctx, name, unit),
        measure=measure,
        tell=tell,
        backup=lambda facts, now: upkeep.run_nightly(
            ctx.paths, ctx.config.get("backup", "keep"), facts, now
        ),
        update=lambda facts, now: upkeep.run_update(ctx.paths, facts, now, update),
        moved=moved,
    )


def overview(ctx: Context, unit: services.Runit) -> dict[str, Any]:
    """Para o painel."""
    found = checks(ctx, unit, boot_app_cached())
    return {
        "checks": [
            {"name": c.name, "ok": c.status == OK, "detail": c.detail, "how": c.fix} for c in found
        ],
        "guard": guard.summary(ctx.paths),
    }


def print_events(ctx: Context, limit: int, clock: Callable[[], float] = time.time) -> None:
    found = guard.summary(ctx.paths, clock())
    ctx.out("guarda: de pé" if found["alive"] else "guarda: parada; ligue com ryx server always")
    for key, title in (("day", "nas últimas 24 horas"), ("week", "nos últimos 7 dias")):
        if found[key]:
            ctx.out(f"no ar {title}: {found[key]['percent']}% do tempo medido")
    items = journal.events(ctx.paths, limit)
    if not items:
        ctx.out("nada aconteceu ainda")
    for item in items:
        when = time.strftime("%d/%m %H:%M", time.localtime(item["at"]))
        ctx.out(f"{when} [{item['level']}] {item['text']}")
