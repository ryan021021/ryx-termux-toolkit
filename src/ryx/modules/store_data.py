"""`ryx store`: cópia dos dados de um app e a volta dela."""

from __future__ import annotations

import argparse
import shutil
import time
from collections.abc import Callable

from ryx.core.outcome import UserError
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context
from ryx.host import appdata, device, hosting, services
from ryx.modules import store_base
from ryx.shop import store


def copies(ctx: Context, name: str) -> int:
    app = _with_data(ctx, name)
    found = appdata.overview(ctx.paths, app.id)["copies"]
    for item in found:
        when = time.strftime("%d/%m/%Y %H:%M", time.localtime(item["at"]))
        ctx.out(f"{item['name']}: {when}, {store_base.mb(item['bytes'])} MB")
    if not found:
        ctx.out(f"nenhuma cópia; faça uma com: ryx store copy {app.id} --apply --yes")
    return 0


def _with_data(ctx: Context, name: str) -> store.App:
    app = store_base.here(ctx, store.find(name))
    if app.web is None:
        raise UserError(f"{app.name} não guarda dados pela loja")
    return app


def _paused(ctx: Context, app: store.App, work: Callable[[], None]) -> bool:
    """Para o app, faz e liga de novo, mesmo que o meio falhe. True se ele está de pé no fim."""
    unit = hosting.runit(ctx)
    up = app.service in unit.names() and unit.info(app.service).state == services.RUNNING
    if not up:
        if app.web and device.port_open(app.web.port):
            raise UserError(f"o {app.name} parece aberto fora dos serviços; feche antes")
        work()
        return True
    unit.act(app.service, "stop")
    try:
        work()
    finally:
        unit.act(app.service, "start")
    return store.healthy(app)


def copy(ctx: Context, args: argparse.Namespace) -> int:
    app = _with_data(ctx, args.app)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        size = appdata.overview(ctx.paths, app.id)["bytes"]
        if size is None:
            raise UserError(f"{app.name} ainda não gravou nada neste aparelho")
        ctx.out(
            f"[simulação] copiar os dados do {app.name}, {store_base.mb(size)} MB "
            f"({decision.reason})"
        )
        ctx.out("  se estiver no ar, ele para e volta quando a cópia terminar")
        ctx.out(f"  ficam as {appdata.KEEP} cópias mais novas; as mais velhas são apagadas")
        return 0

    def work() -> None:
        path, skipped = appdata.save(ctx.paths, app.id)
        ctx.out(f"cópia pronta: {path.name}, {store_base.mb(path.stat().st_size)} MB")
        if skipped:
            ctx.out(f"  {skipped} atalhos ou soquetes ficaram de fora")

    return _told(ctx, app, _paused(ctx, app, work))


def _told(ctx: Context, app: store.App, fine: bool) -> int:
    if not fine:
        ctx.out(f"{app.name} não voltou a responder; veja: ryx server logs {app.service}")
    return 0 if fine else 1


def restore(ctx: Context, args: argparse.Namespace) -> int:
    app = _with_data(ctx, args.app)
    path = appdata.check(ctx.paths, app.id, args.copy)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] voltar os dados do {app.name} para {path.name} ({decision.reason})")
        ctx.out("  os dados de agora viram uma cópia antes, para dar para desfazer")
        return 0
    box = appdata.unpack(ctx.paths, app.id, path)

    def work() -> None:
        if appdata.data(ctx.paths, app.id).is_dir():
            now, _skipped = appdata.save(ctx.paths, app.id, spare=path.name)
            ctx.out(f"os dados de agora ficaram em {now.name}")
        appdata.swap(ctx.paths, app.id, box)
        ctx.out(f"{app.name}: dados de {path.name} de volta")

    try:
        fine = _paused(ctx, app, work)
    finally:
        if not (box / appdata.BEFORE).exists():  # troca pela metade: ali estão os dados de antes
            shutil.rmtree(box, ignore_errors=True)
    return _told(ctx, app, fine)
