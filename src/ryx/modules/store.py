"""Loja de apps do Termux: ver, buscar, instalar, tirar e pôr no ar em 127.0.0.1."""

from __future__ import annotations

import argparse
import http.client
import os
import shutil
import subprocess  # noqa: S404
import time
from collections.abc import Callable
from pathlib import Path

from ryx import appdata, journal, services, store, upkeep
from ryx.modules import UserError, add_apply_flags, server
from ryx.permissions import Risk, decide
from ryx.registry import Context, ModuleSpec
from ryx.text import printable

SPEC = ModuleSpec("store", "Loja: apps do Termux para instalar e deixar no ar")
PKG_TIMEOUT_S = 1800
HEALTH_WAIT_S = 20


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("store", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="a vitrine, com o que já está instalado")
    search = actions.add_parser("search", help="busca em todos os pacotes do Termux")
    search.add_argument("text", nargs="+")
    actions.add_parser("info", help="a ficha de um app: versão, tamanho e site").add_argument("app")
    actions.add_parser("updates", help="o que tem versão nova")
    add_apply_flags(actions.add_parser("update", help="atualiza tudo o que tem versão nova"))
    auto = actions.add_parser("auto", help="liga ou desliga a atualização de todo dia")
    auto.add_argument("power", choices=("on", "off"))
    add_apply_flags(auto)
    actions.add_parser("kits", help="conjuntos prontos de apps")
    kit = actions.add_parser("kit", help="instala um conjunto de uma vez")
    kit.add_argument("kit", choices=tuple(store.KITS))
    add_apply_flags(kit)
    texts = {
        "install": "baixa e instala um app da vitrine ou um pacote do Termux",
        "remove": "desinstala; os dados do app ficam",
        "serve": "deixa o app no ar neste aparelho, só em 127.0.0.1",
    }
    for name, text in texts.items():
        item = actions.add_parser(name, help=text)
        item.add_argument("app")
        if name == "install":
            item.add_argument("--serve", action="store_true", help="e já deixa o app no ar")
        add_apply_flags(item)
    copy = actions.add_parser("copy", help="copia os dados de um app; ele para e volta")
    copy.add_argument("app")
    add_apply_flags(copy)
    actions.add_parser("copies", help="as cópias dos dados de um app").add_argument("app")
    restore = actions.add_parser("restore", help="volta uma cópia dos dados de um app")
    restore.add_argument("app")
    restore.add_argument("copy")
    add_apply_flags(restore)


def _list(ctx: Context) -> int:
    installed = store.Store().installed()
    group = ""
    for item in store.overview(installed, {}):
        if item["group"] != group:
            group = str(item["group"])
            ctx.out(f"\n{group}")
        have = {True: "instalado", False: f"{item['mb']} MB", None: "não sei se está instalado"}
        ctx.out(f"  {item['id']}: {item['about']} ({have[item['installed']]})")
    return 0


def _search(ctx: Context, text: str) -> int:
    found = store.Store().search(text)
    if not found:
        ctx.out("nada com esse nome no repositório do Termux")
        return 1
    for name, about in found:
        ctx.out(f"{name}: {printable(about, 160)}")
    ctx.out("para instalar: ryx store install NOME --apply --yes")
    return 0


def _info(ctx: Context, name: str) -> int:
    package, app = store.package_name(name), store.CATALOGUE.get(name)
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


def _updates(ctx: Context, args: argparse.Namespace) -> int:
    """Tudo junto: no Termux, atualizar um pacote só pode deixar os outros sem abrir."""
    go = decide(Risk.SENSITIVE, args.apply, args.yes) if args.action == "update" else None
    if go and go.execute:  # a lista guardada pode ser velha: confere com a de agora
        _pkg(ctx, "update")
    found = store.Store().updates()
    if not found.updates and not found.adds:
        ctx.out("tudo na versão mais nova que este aparelho conhece")
        return 0
    if args.action == "updates":
        for name, old, new in found.versions:
            ctx.out(f"{name}: {old} -> {new}")
        ctx.out("para atualizar tudo: ryx store update --apply --yes")
        return 0
    if go and not go.execute:
        ctx.out(f"[simulação] atualizar os pacotes do Termux ({go.reason}):")
        for line in found.lines():
            ctx.out(line)
        ctx.out("  config que você mudou fica como está; app da loja que estava no ar é religado")
        return 0
    try:
        _pkg(ctx, "upgrade", "-y", "-o", "Dpkg::Options::=--force-confold")
    except UserError as exc:
        journal.note(ctx.paths, "atualização", journal.BAD, f"A atualização falhou: {exc}")
        raise
    broken = _refresh(ctx, set(found.updates))
    text = f"Pacotes atualizados: {len(found.updates)}."
    if broken:
        text += f" Não voltaram ao ar: {', '.join(broken)}."
    journal.note(ctx.paths, "atualização", journal.BAD if broken else journal.INFO, text)
    ctx.out(text)
    return 1 if broken else 0


def _refresh(ctx: Context, updated: set[str]) -> list[str]:
    """Religa os apps da loja que mudaram de versão. Devolve os que não voltaram a responder."""
    unit, broken = server.runit(ctx), []
    known = set(unit.names()) if unit.installed else set()
    for app in store.APPS:
        if app.web is None or app.package not in updated or app.id not in known:
            continue
        if not unit.managed(app.id) or unit.info(app.id).state != services.RUNNING:
            continue
        try:
            unit.act(app.id, "restart")
            back = healthy(app)
        except UserError:
            back = False
        ctx.out(f"{app.name}: {'religado' if back else 'não voltou a responder'}")
        if not back:
            broken.append(app.name)
    return broken


def _auto(ctx: Context, args: argparse.Namespace) -> int:
    on = args.power == "on"
    decision = decide(Risk.SENSITIVE if on else Risk.REVERSIBLE, args.apply, args.yes)
    if not decision.execute:
        verb = "ligar" if on else "desligar"
        ctx.out(f"[simulação] {verb} a atualização de todo dia ({decision.reason})")
        if on:
            ctx.out("  a guarda atualiza todos os pacotes do Termux uma vez por dia, na tomada")
        return 0
    upkeep.set_nightly(ctx.paths, on, upkeep.UPDATE)
    ctx.out(f"atualização de todo dia {'ligada; quem faz é a guarda' if on else 'desligada'}")
    return 0


def _kits(ctx: Context) -> int:
    for kit in store.kits(store.Store().installed()):
        ctx.out(f"{kit['id']}: {kit['name']}. {kit['about']} ({kit['mb']} MB)")
        ctx.out(f"  {', '.join(kit['apps'])}")
    return 0


def _kit(ctx: Context, args: argparse.Namespace) -> int:
    kit, shop = store.KITS[args.kit], store.Store()
    shop.require()
    installed = shop.installed() or set()
    missing = [store.CATALOGUE[x].package for x in kit.apps]
    missing = [name for name in missing if name not in installed]
    if not missing:
        ctx.out(f"{kit.name}: já está tudo instalado")
        return 0
    change = shop.change("install", *missing)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] instalar {kit.name} ({decision.reason}):")
        for line in change.lines():
            ctx.out(line)
        _room(ctx, shop, change)
        return 0
    _room(ctx, shop, change)
    _pkg(ctx, "install", "-y", *missing)
    ctx.out(f"{kit.name}: instalado")
    for name in kit.apps:
        if store.CATALOGUE[name].web:
            ctx.out(f"para deixar no ar: ryx store serve {name} --apply --yes")
    return 0


def _pkg(ctx: Context, verb: str, *options: str) -> None:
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


def _room(ctx: Context, shop: store.Store, change: store.Change) -> None:
    """Diz o peso com as dependências, e recusa o que encheria o celular."""
    weight = shop.weigh(change)
    if weight is None:
        ctx.out("  tamanho: o apt não soube dizer")
        return
    download, grows = weight
    ctx.out(f"  baixa {_mb(download)} MB e ocupa {_mb(grows)} MB")
    appdata.room(ctx.paths.home, download + grows)


def _mb(size: int) -> int:
    return max(1, round(size / 1024**2))


def _change(ctx: Context, args: argparse.Namespace) -> int:
    package = store.package_name(args.app)
    shop, app = store.Store(), store.by_package(store.package_name(args.app))
    shop.require()
    installed = shop.installed() or set()
    install = args.action == "install"
    serve = install and getattr(args, "serve", False)
    if serve:
        if app is None or app.web is None:
            raise UserError(f"{package} não tem página própria; instale sem o --serve")
        args.app = app.id
        server.runit(ctx).require()
        if package in installed:
            return _serve(ctx, args)
        if server.port_open(app.web.port):  # antes de baixar, e não depois
            raise UserError(f"a porta {app.web.port} já está em uso; o {app.name} não abriria")
    if install and package in installed:
        ctx.out(f"{package} já está instalado")
        return 0
    if not install and package not in installed:
        ctx.out(f"{package} não está instalado")
        return 0
    hosted = not install and app is not None and _hosted(ctx, app)
    change = shop.change(args.action, package)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        verb = "instalar" if install else "desinstalar"
        ctx.out(f"[simulação] {verb} {package} ({decision.reason}):")
        for line in change.lines():
            ctx.out(line)
        if install:
            _room(ctx, shop, change)
            ctx.out("  vem do repositório do Termux e roda com as mesmas permissões que ele")
        else:
            if hosted:
                ctx.out("  sai do ar primeiro, e o serviço dele é apagado")
            ctx.out("  os dados que o app gravou ficam onde estão")
        if serve and app and app.web:
            ctx.out(f"  depois sobe em 127.0.0.1:{app.web.port}, só neste aparelho, "
                    "e volta sozinho se cair")  # fmt: skip
            if app.web.note:
                ctx.out(f"  {app.web.note}")
        return 0
    if install:
        _room(ctx, shop, change)
    if hosted and app:
        server.runit(ctx).remove(app.id)
        ctx.out(f"{app.name}: fora do ar")
    _pkg(ctx, "install" if install else "uninstall", "-y", package)
    ctx.out(f"{package}: {'instalado' if install else 'desinstalado'}")
    if serve:
        return _serve(ctx, args)
    if install and app and app.web:
        ctx.out(f"para deixar no ar: ryx store serve {app.id} --apply --yes")
    elif install and app and app.start:
        ctx.out(f"para abrir: {app.start}")
    return 0


def _hosted(ctx: Context, app: store.App) -> bool:
    """O app é um serviço que dá para apagar? Um que a pessoa mudou não é tocado."""
    unit = server.runit(ctx)
    if app.id not in unit.names():
        return False
    unit.check_removable(app.id)
    return True


# ---- cópia dos dados ----------------------------------------------------------------------------


def _copies(ctx: Context, name: str) -> int:
    app = _with_data(name)
    found = appdata.overview(ctx.paths, app.id)["copies"]
    for item in found:
        when = time.strftime("%d/%m/%Y %H:%M", time.localtime(item["at"]))
        ctx.out(f"{item['name']}: {when}, {_mb(item['bytes'])} MB")
    if not found:
        ctx.out(f"nenhuma cópia; faça uma com: ryx store copy {app.id} --apply --yes")
    return 0


def _with_data(name: str) -> store.App:
    app = store.find(name)
    if app.web is None:
        raise UserError(f"{app.name} não guarda dados pela loja")
    return app


def _paused(ctx: Context, app: store.App, work: Callable[[], None]) -> bool:
    """Para o app, faz e liga de novo, mesmo que o meio falhe. True se ele está de pé no fim."""
    unit = server.runit(ctx)
    up = app.id in unit.names() and unit.info(app.id).state == services.RUNNING
    if not up:
        if app.web and server.port_open(app.web.port):
            raise UserError(f"o {app.name} parece aberto fora dos serviços; feche antes")
        work()
        return True
    unit.act(app.id, "stop")
    try:
        work()
    finally:
        unit.act(app.id, "start")
    return healthy(app)


def _copy(ctx: Context, args: argparse.Namespace) -> int:
    app = _with_data(args.app)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        size = appdata.overview(ctx.paths, app.id)["bytes"]
        if size is None:
            raise UserError(f"{app.name} ainda não gravou nada neste aparelho")
        ctx.out(f"[simulação] copiar os dados do {app.name}, {_mb(size)} MB ({decision.reason})")
        ctx.out("  se estiver no ar, ele para e volta quando a cópia terminar")
        ctx.out(f"  ficam as {appdata.KEEP} cópias mais novas; as mais velhas são apagadas")
        return 0

    def work() -> None:
        path, skipped = appdata.save(ctx.paths, app.id)
        ctx.out(f"cópia pronta: {path.name}, {_mb(path.stat().st_size)} MB")
        if skipped:
            ctx.out(f"  {skipped} atalhos ou soquetes ficaram de fora")

    return _told(ctx, app, _paused(ctx, app, work))


def _told(ctx: Context, app: store.App, fine: bool) -> int:
    if not fine:
        ctx.out(f"{app.name} não voltou a responder; veja: ryx server logs {app.id}")
    return 0 if fine else 1


def _restore(ctx: Context, args: argparse.Namespace) -> int:
    app = _with_data(args.app)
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


def healthy(app: store.App, wait_s: float = HEALTH_WAIT_S) -> bool:
    """O app responde na porta dele? Tenta até o prazo: programa grande demora a abrir."""
    if app.web is None:
        return False
    end = time.monotonic() + wait_s
    while not app.web.page:  # banco ou fila: não fala HTTP, basta aceitar conexão
        if server.port_open(app.web.port):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(1)
    while True:
        connection = http.client.HTTPConnection("127.0.0.1", app.web.port, timeout=3)
        try:
            connection.request("GET", app.web.health)
            if connection.getresponse().status < 500:
                return True
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        if time.monotonic() >= end:
            return False
        time.sleep(1)


def _serve(ctx: Context, args: argparse.Namespace) -> int:
    app = store.find(args.app)
    argv = store.command(app, ctx.paths.home)
    web = app.web
    if web is None:  # `command` já recusou; aqui é só para o tipo
        return 1
    if (store.Store().installed() or set()).isdisjoint({app.package}):
        raise UserError(f"instale antes: ryx store install {app.id} --apply --yes")
    unit = server.runit(ctx)
    unit.require()
    up = app.id in unit.names() and unit.info(app.id).state == services.RUNNING
    if not up and server.port_open(web.port):
        raise UserError(f"a porta {web.port} já está em uso; o {app.name} pode já estar aberto")
    folder = store.data_dir(app, ctx.paths.home)
    where = f"{'http://' if web.page else ''}127.0.0.1:{web.port}"
    notes = [f"abre em {where}, só neste aparelho"]
    notes += [web.note] if web.note else []
    if args.apply and args.yes:
        first = store.prepare(app, ctx.paths.home)
        if first:
            ctx.out(f"preparando o {app.name} pela primeira vez")
            _first_time(first, folder, web.made.partition("/")[0])
    if not server.host(ctx, app.id, argv, folder, args.apply, args.yes, notes):
        return 0
    if healthy(app):
        ctx.out(f"{app.name} respondeu em {where}")
        if web.note:
            ctx.out(web.note)
        return 0
    ctx.out(f"{app.name} está de pé, mas ainda não respondeu; veja: ryx server logs {app.id}")
    return 1


def _first_time(argv: list[str], folder: Path, made: str) -> None:
    try:
        code = subprocess.run(  # noqa: S603 — comando escrito na vitrine
            argv, cwd=folder, stdin=subprocess.DEVNULL, timeout=600, check=False
        ).returncode
        why = f"terminou com erro {code}; veja as linhas acima"
    except (OSError, subprocess.SubprocessError) as exc:
        code, why = 1, f"não rodou ({type(exc).__name__})"
    if code == 0:
        return
    if made and (folder / made).exists():  # pela metade: a próxima vez começaria em cima disso
        aside = folder / f"{made}-incompleto-{int(time.time())}"
        os.rename(folder / made, aside)
        why += f"; o que ficou pela metade está em {aside.name}"
    raise UserError(f"{argv[0]} {why}")


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action == "info":
        return _info(ctx, args.app)
    if args.action in ("update", "updates"):
        return _updates(ctx, args)
    if args.action == "auto":
        return _auto(ctx, args)
    if args.action == "kits":
        return _kits(ctx)
    if args.action == "kit":
        return _kit(ctx, args)
    if args.action == "list":
        return _list(ctx)
    if args.action == "copies":
        return _copies(ctx, args.app)
    if args.action == "copy":
        return _copy(ctx, args)
    if args.action == "restore":
        return _restore(ctx, args)
    if args.action == "search":
        return _search(ctx, " ".join(args.text))
    return _serve(ctx, args) if args.action == "serve" else _change(ctx, args)
