"""`ryx store`: ver. Lista, busca, ficha, fontes e kits; não muda nada."""

from __future__ import annotations

from pathlib import Path

from ryx.core.registry import Context
from ryx.core.text import printable
from ryx.modules import store_base
from ryx.shop import outside, sources, store


def listing(ctx: Context) -> int:
    group = ""
    for item in store.overview(store_base.now_installed(ctx), {}, chosen=store.ports(ctx.paths)):
        if item["group"] != group:
            group = str(item["group"])
            ctx.out(f"\n{group}")
        have = {True: "instalado", False: f"{item['mb']} MB", None: "não sei se está instalado"}
        ctx.out(f"  {item['id']}: {item['about']} ({have[item['installed']]})")
    return 0


def search(ctx: Context, text: str) -> int:
    found = store.Store().search(text)
    if not found:
        ctx.out("nada com esse nome no repositório do Termux")
        return 1
    for name, about in found:
        ctx.out(f"{name}: {printable(about, 160)}")
    ctx.out("para instalar: ryx store install NOME --apply --yes")
    return 0


def info(ctx: Context, name: str) -> int:
    package, app = store.package_name(name), store.CATALOGUE.get(name)
    app = store_base.here(ctx, app) if app else None
    if app and app.outside:
        return _info_outside(ctx, app, app.outside)
    shop = store.Store()
    found, installed = shop.info(package), shop.installed()
    ctx.out(f"{app.name if app else package}: {app.about if app else found['about']}")
    ctx.out(f"  versão {found['version']}, {found['download_mb']} MB para baixar, "
            f"{found['mb']} MB depois")  # fmt: skip
    if installed is not None:
        ctx.out("  instalado" if package in installed else "  não instalado")
    if found["site"]:
        ctx.out(f"  site: {found['site']}")
    if found["depends"]:
        ctx.out(f"  usa: {', '.join(found['depends'])}")
    if app and app.web:
        ctx.out(f"  fica no ar em 127.0.0.1:{app.web.port}. {app.web.note}".rstrip())
    return 0


def _info_outside(ctx: Context, app: store.App, item: outside.Outside) -> int:
    ctx.out(f"{app.name}: {app.about}")
    ctx.out(f"  versão {item.version}, do {item.place}, {app.mb} MB depois")
    ctx.out("  instalado" if outside.version(ctx.paths, app.id) else "  não instalado")
    ctx.out(f"  site: {item.site}")
    if app.web:
        ctx.out(f"  fica no ar em 127.0.0.1:{app.web.port}. {app.web.note}".rstrip())
    return 0


def list_sources(ctx: Context) -> int:
    store.Store().require()
    for item in sources.overview(Path(store.prefix())):
        have = f"{item['count'] or 'não sei quantos'} pacotes" if item["on"] else "desligada"
        ctx.out(f"{item['id']}: {item['name']} ({have})")
        ctx.out(f"  {item['about']}")
    return 0


def list_kits(ctx: Context) -> int:
    for kit in store.kits(store_base.now_installed(ctx)):
        ctx.out(f"{kit['id']}: {kit['name']}. {kit['about']} ({kit['mb']} MB)")
        ctx.out(f"  {', '.join(kit['apps'])}")
    return 0
