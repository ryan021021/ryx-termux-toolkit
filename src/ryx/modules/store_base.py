"""O que os comandos da loja dividem: o que está instalado, o pkg, o espaço e a porta."""

from __future__ import annotations

import subprocess

from ryx.core import capabilities
from ryx.core.outcome import UserError
from ryx.core.registry import Context
from ryx.host import appdata, device, hosting
from ryx.host.projects import free_port
from ryx.shop import store

PKG_TIMEOUT_S = 1800


def now_installed(ctx: Context) -> set[str] | None:
    """Pacotes do Termux mais os programas de fora dele, pelo id."""
    found = store.Store().installed()
    return None if found is None else found | set(store.programs(ctx.paths))


def here(ctx: Context, app: store.App) -> store.App:
    return store.here(app, store.ports(ctx.paths))


def seat(ctx: Context, app: store.App) -> store.App:
    """O app numa porta que dá para usar: a dele, ou outra se a dele já é de outro programa."""
    app = here(ctx, app)
    if app.web is None:
        raise UserError(f"{app.name} não tem página própria; instale sem o --serve")
    unit = hosting.runit(ctx)
    unit.require()
    if app.service in unit.names() or not device.port_open(app.web.port):
        return app
    if store.tied(app, ctx.paths.home):
        raise UserError(
            f"a porta {app.web.port} está com outro programa, e a config que o {app.name} já tem "
            "neste celular usa ela; feche o outro ou mude a config"
        )
    taken = {x.web.port for x in store.APPS if x.web} | set(store.ports(ctx.paths).values())
    port = free_port(taken, store.SPARE)
    ctx.out(f"a porta {app.web.port} já é de outro programa: o {app.name} fica na {port}")
    return store.on_port(store.find(app.id), port)


def pkg(ctx: Context, verb: str, *options: str) -> None:
    try:
        done = subprocess.run(  # noqa: S603
            ["pkg", verb, *options],  # noqa: S607
            stdin=subprocess.DEVNULL,
            timeout=PKG_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise UserError(
            f"o pkg passou de {PKG_TIMEOUT_S} s; confira com: dpkg --audit antes de repetir"
        ) from exc
    except OSError as exc:
        raise UserError(f"não consegui rodar o pkg: {exc.strerror}") from exc
    if done.returncode != 0:
        raise UserError(f"o pkg terminou com erro {done.returncode}; veja as linhas acima")
    ctx.logger.info("loja: pkg %s %s", verb, " ".join(options))


def check_room(ctx: Context, shop: store.Store, change: store.Change, extra_mb: int = 0) -> None:
    """Diz o peso com as dependências, e recusa o que encheria o celular."""
    weight = shop.weigh(change)
    if extra_mb:  # de fora do Termux: o tamanho medido, e o mesmo tanto enquanto monta
        ctx.out(f"  ocupa uns {extra_mb + mb(weight[1] if weight else 1)} MB")
        need = 2 * extra_mb * 1024**2 + (sum(weight) if weight else 0)
        appdata.room(ctx.paths.home, need)
        return
    if weight is None:
        ctx.out("  tamanho: o apt não soube dizer")
        return
    download, grows = weight
    ctx.out(f"  baixa {mb(download)} MB e ocupa {mb(grows)} MB")
    appdata.room(ctx.paths.home, download + grows)


def mb(size: int) -> int:
    return max(1, round(size / 1024**2))


def memory(ctx: Context, app: store.App) -> None:
    if not app.ram:
        return
    path = capabilities.READABLE["proc.meminfo"]
    free, total = capabilities.read_mem_available_mb(path), capabilities.read_mem_total_mb(path)
    text = f"  usa uns {app.ram} MB de memória"
    if free is not None and total is not None:
        text += f"; este celular tem {free} MB livres, de {total}"
        if app.ram > free:
            text += ". Vai ficar apertado"
    ctx.out(text)
