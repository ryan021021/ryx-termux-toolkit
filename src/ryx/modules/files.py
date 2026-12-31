"""Arquivos do servidor, em prateleiras (ADR-0025)."""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from ryx.core.outcome import UserError, add_apply_flags
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context, ModuleSpec
from ryx.core.text import printable
from ryx.host import files

SPEC = ModuleSpec("files", "Arquivos do servidor: ver, guardar, baixar e lixeira")


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("files", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("shelves", help="as pastas que existem")
    listing = actions.add_parser("list", help="o que há numa pasta")
    listing.add_argument("shelf")
    listing.add_argument("path", nargs="?", default="")
    put = actions.add_parser("put", help="copia um arquivo para o servidor")
    put.add_argument("file")
    put.add_argument("shelf")
    put.add_argument("path", nargs="?", default="", help="pasta de destino")
    add_apply_flags(put)
    trash = actions.add_parser("trash", help="manda para a lixeira")
    trash.add_argument("shelf")
    trash.add_argument("path")
    add_apply_flags(trash)
    actions.add_parser("trashed", help="o que está na lixeira")
    restore = actions.add_parser("restore", help="tira da lixeira")
    restore.add_argument("shelf")
    restore.add_argument("id")
    add_apply_flags(restore)
    add_apply_flags(actions.add_parser("empty", help="apaga de vez o que está na lixeira"))


def human(size: float) -> str:
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _show(ctx: Context, args: argparse.Namespace) -> int:
    if args.action == "shelves":
        for shelf in files.shelves(ctx.paths).values():
            mode = "" if shelf.writable else " (só para ver)"
            ctx.out(f"{shelf.id}: {shelf.about}{mode}")
            ctx.out(f"  {shelf.path}")
        return 0
    if args.action == "trashed":
        items = files.trash_list(ctx.paths)
        for item in items:
            when = time.strftime("%d/%m %H:%M", time.localtime(item["at"]))
            ctx.out(f"{item['id']} {item['shelf']}/{printable(item['path'], 300)} ({when})")
        if not items:
            ctx.out("lixeira vazia")
        return 0
    found = files.listing(ctx.paths, args.shelf, args.path)
    for item in found["items"]:
        size = "" if item["size"] is None else f" ({human(item['size'])})"
        mark = "/" if item["kind"] == "pasta" else ""
        ctx.out(f"{printable(item['name'], 300)}{mark}{size}")
    if not found["items"]:
        ctx.out("vazia")
    if found["more"]:
        ctx.out(f"e mais: só mostro os primeiros {files.MAX_LISTED}")
    return 0


def _put(ctx: Context, args: argparse.Namespace) -> int:
    source = Path(args.file).expanduser()
    if not source.is_file():
        raise UserError(f"não achei o arquivo: {source}")
    size = source.stat().st_size
    target = f"{args.path}/{source.name}".lstrip("/")
    files.locate(files.shelf(ctx.paths, args.shelf), target, exists=False)
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] copiar {human(size)} para {args.shelf}/{target} ({decision.reason})")
        return 0
    with source.open("rb") as handle:
        done = files.receive(ctx.paths, args.shelf, target, size, handle.read)
    ctx.out(f"guardado: {args.shelf}/{done['name']} ({human(size)})")
    return 0


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action in ("shelves", "list", "trashed"):
        return _show(ctx, args)
    if args.action == "put":
        return _put(ctx, args)
    if args.action == "empty":
        count, size = files.empty_trash(ctx.paths, False)
        decision = decide(Risk.SENSITIVE, args.apply, args.yes)
        if not decision.execute:
            ctx.out(
                f"[simulação] apagar de vez {count} item(ns), {human(size)} ({decision.reason})"
            )
            return 0
        files.empty_trash(ctx.paths, True)
        ctx.out(f"apagado de vez: {count} item(ns), {human(size)}")
        return 0
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    if args.action == "trash":
        files.locate(files.shelf(ctx.paths, args.shelf), args.path)
        if not decision.execute:
            ctx.out(f"[simulação] {args.shelf}/{args.path} vai para a lixeira ({decision.reason})")
            return 0
        ident = files.trash(ctx.paths, args.shelf, args.path)
        ctx.out(f"na lixeira; para voltar: ryx files restore {args.shelf} {ident} --apply")
        return 0
    if not decision.execute:
        ctx.out(f"[simulação] tirar {args.id} da lixeira ({decision.reason})")
        return 0
    ctx.out(f"voltou para {args.shelf}/{files.restore(ctx.paths, args.shelf, args.id)}")
    return 0
