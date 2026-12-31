"""O celular como servidor: estado do sshd e serviços da pessoa no runit do Termux (ADR-0014)."""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import sys
from pathlib import Path

from ryx.core.locks import LockBusy, exclusive
from ryx.core.logger import redact
from ryx.core.outcome import UserError, add_apply_flags, report
from ryx.core.permissions import Risk, decide, inside
from ryx.core.registry import Context, ModuleSpec
from ryx.core.state import write_atomic
from ryx.core.text import printable
from ryx.host import boot, device, hosting, phones, services, sshd
from ryx.host.hosting import STATE_TEXT

SPEC = ModuleSpec(
    "server", "Servidor no celular: SSH, serviços seus, registro e início com o aparelho"
)


# ---- serviços da pessoa -------------------------------------------------------------------------


def _list(ctx: Context, args: argparse.Namespace) -> int:
    unit = hosting.runit(ctx)
    unit.require()
    found = unit.list()
    if args.json:
        ctx.out(json.dumps([item.as_dict() for item in found], ensure_ascii=False))
        return 0
    if not found:
        ctx.out("nenhum serviço cadastrado; veja: ryx server create --help")
    for item in found:
        auto = "liga sozinho" if item.enabled else "só à mão"
        since = f" há {item.seconds} s" if item.seconds is not None else ""
        owner = ", do ryx" if item.managed else ""
        note = f": {item.detail}" if item.detail else ""
        ctx.out(f"{item.name}: {STATE_TEXT[item.state]}{since} ({auto}{owner}){note}")
    return 0


def _logs(ctx: Context, args: argparse.Namespace) -> int:
    lines = hosting.runit(ctx).tail(args.name, args.lines)
    if lines is None:
        ctx.out(f"{args.name} ainda não gravou registro")
        return 0
    for line in lines:
        ctx.out(redact(printable(redact(line), 2000)))
    return 0


def _create(ctx: Context, args: argparse.Namespace) -> int:
    unit = hosting.runit(ctx)
    folder = Path(args.dir).expanduser().resolve() if args.dir else ctx.paths.home
    command = unit.prepare(args.name, args.program, folder)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] cadastrar o serviço {args.name} ({decision.reason}):")
        ctx.out(f"  programa: {shlex.join(command)}")
        ctx.out(f"  pasta: {folder}")
        ctx.out(
            "  nasce parado; o programa roda com as mesmas permissões do Termux, sem isolamento"
        )
        ctx.out("  quem define o endereço e a porta é o programa: prefira 127.0.0.1")
        return 0
    unit.create(args.name, command, folder)
    ctx.logger.info("serviço %s cadastrado", args.name)
    ctx.out(f"{args.name}: cadastrado, parado")
    ctx.out(f"para ligar agora: ryx server start {args.name} --apply --yes")
    ctx.out(f"para ligar sempre: ryx server enable {args.name} --apply --yes")
    return 0


def _remove(ctx: Context, args: argparse.Namespace) -> int:
    unit = hosting.runit(ctx)
    unit.check_removable(args.name)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] parar e apagar o cadastro de {args.name} ({decision.reason})")
        return 0
    unit.remove(args.name)
    ctx.logger.info("serviço %s removido", args.name)
    ctx.out(f"{args.name}: removido; o programa e o registro em {unit.logs / args.name} ficaram")
    return 0


# ---- preparo do SSH -----------------------------------------------------------------------------


def _boot(ctx: Context, args: argparse.Namespace) -> int:
    home = ctx.paths.home
    path, found = boot.boot_file(home, boot.SERVER), boot.inspect(home, boot.SERVER)
    if args.boot_action == "status":
        ctx.out(f"{path}: {found}")
        if found == boot.MANAGED:
            ctx.out("só roda com o app Termux:Boot instalado e aberto uma vez; o ryx não confere")
        return 0
    if found == boot.FOREIGN:
        raise UserError(f"{path} {found}; não mexo nele. Resolva à mão")
    if args.boot_action == "remove":
        if found == boot.MISSING:
            ctx.out(f"{path}: nada a fazer")
            return 0
        decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
        if not decision.execute:
            ctx.out(f"[simulação] apagar {path} ({decision.reason})")
            return 0
        path.unlink()
        ctx.out(f"{path}: apagado")
        return 0
    unit = hosting.runit(ctx)
    unit.require()
    if ctx.config.get("worker", "profile") == "personal":
        raise UserError(
            "perfil personal não liga nada no boot; se este aparelho é o servidor, "
            'ponha [worker] profile = "dedicated" na config'
        )
    if not inside(home, path):
        raise UserError(f"{path} aponta para fora do HOME; não gravo ali")
    text = boot.render_server(str(unit.prefix))
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] gravar {path} ({decision.reason}):")
        for line in text.splitlines():
            ctx.out(f"  {line}")
        return 0
    write_atomic(path, text)
    path.chmod(0o700)
    ctx.out(f"{path}: gravado; liga o servidor junto com o aparelho e segura ele acordado")
    ctx.out("falta instalar o app Termux:Boot e abrir uma vez; o ryx não confere isso")
    return 0


def _always(ctx: Context, args: argparse.Namespace) -> int:
    """Pedir este comando já é dizer que o aparelho é um servidor: vale em qualquer perfil."""
    from ryx.ops import always

    unit = hosting.runit(ctx)
    app = always.boot_app()
    found = always.checks(ctx, unit, app)
    if not args.apply:
        report(ctx, found)
        ctx.out("para arrumar o que dá: ryx server always --apply --yes")
        return 0
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        report(ctx, found)
        ctx.out(f"[simulação] ligar o que falta ({decision.reason})")
        return 0
    always.fix(ctx)
    ctx.logger.info("servidor sempre ligado")
    report(ctx, always.checks(ctx, unit, app))
    return 0


def _guard(ctx: Context, _args: argparse.Namespace) -> int:
    from ryx.host import guard
    from ryx.ops import always

    try:
        with exclusive(guard.lock_path(ctx.paths), 3.0):
            ctx.out("guarda no ar; Ctrl-C encerra")
            sys.stdout.flush()
            guard.Guard(ctx.paths, always.eyes(ctx), ctx.logger).run()
    except LockBusy:
        raise UserError("a guarda já está rodando neste aparelho") from None
    return 0


def _events(ctx: Context, args: argparse.Namespace) -> int:
    from ryx.ops import always

    always.print_events(ctx, args.lines)
    return 0


def _space(ctx: Context, _args: argparse.Namespace) -> int:
    from ryx.host import upkeep
    from ryx.modules.files import human

    prefix = Path(ctx.platform.prefix) if ctx.platform.prefix else None
    disk = shutil.disk_usage(ctx.paths.home)
    ctx.out(f"livre: {human(disk.free)} de {human(disk.total)}")
    for item in upkeep.usage(ctx.paths, prefix):
        mark = " (dá para limpar)" if item["clean"] and item["bytes"] else ""
        ctx.out(f"{item['title']}: {human(item['bytes'])}{mark}")
    return 0


def _clean(ctx: Context, args: argparse.Namespace) -> int:
    from ryx.host import upkeep
    from ryx.modules.files import human

    prefix = Path(ctx.platform.prefix) if ctx.platform.prefix else None
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    found = upkeep.clean(ctx.paths, prefix, decision.execute)
    if not found:
        ctx.out("nada para limpar")
    elif not decision.execute:
        ctx.out(f"[simulação] apagar o que se baixa de novo ({decision.reason}):")
    for title, size in found:
        ctx.out(f"  {title}: {human(size)}")
    return 0


def _phone(ctx: Context, _args: argparse.Namespace) -> int:
    if not ctx.platform.is_termux:
        raise UserError("isto é para o celular: rode no Termux")
    found = phones.look(ctx.platform)
    ram = f"{found.ram_mb / 1024:.1f} GB" if found.ram_mb else None
    rows = (
        ("aparelho", " ".join(x for x in (found.brand, found.model) if x)),
        ("processador", " ".join(x for x in (found.chip, found.abi) if x)),
        ("núcleos", found.cores),
        ("memória", ram),
        ("Android", found.android),
        ("Termux", found.termux),
    )
    for name, value in rows:
        ctx.out(f"{name}: {value or 'não medido'}")
    return report(ctx, phones.checks(found))


def _nightly(ctx: Context, args: argparse.Namespace) -> int:
    from ryx.host import upkeep

    on = args.power == "on"
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] {'ligar' if on else 'desligar'} o backup diário ({decision.reason})")
        return 0
    upkeep.set_nightly(ctx.paths, on)
    ctx.out("backup diário ligado; quem faz é a guarda" if on else "backup diário desligado")
    return 0


def _end(ctx: Context, args: argparse.Namespace) -> int:
    from ryx.host import upkeep

    unit = hosting.runit(ctx)
    found = upkeep.target(args.pid, unit.list() if unit.installed else [])
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] encerrar {found['name']}, processo {args.pid} ({decision.reason})")
        return 0
    if not upkeep.end(args.pid, found["seconds"]):
        raise UserError(f"{found['name']} não encerrou")
    ctx.out(f"{found['name']}: encerrado")
    return 0


# ---- visão geral --------------------------------------------------------------------------------


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("server", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="confere sshd, serviços e wake-lock")
    add_apply_flags(actions.add_parser("setup", help="SSH só com chave e sshd sempre de pé"))
    add_apply_flags(
        actions.add_parser("always", help="confere e deixa o servidor voltando sozinho")
    )
    actions.add_parser("guard", help="olha os serviços até ser encerrada; feita para ser serviço")
    events = actions.add_parser("events", help="o que aconteceu com o servidor")
    events.add_argument("--lines", type=int, default=30, choices=range(1, 501), metavar="1-500")
    actions.add_parser("space", help="o que ocupa o armazenamento")
    add_apply_flags(actions.add_parser("clean", help="apaga sobras que se baixam de novo"))
    actions.add_parser("phone", help="o que é este celular e o que pode derrubar o servidor nele")
    nightly = actions.add_parser("nightly", help="liga ou desliga o backup de todo dia")
    nightly.add_argument("power", choices=("on", "off"))
    add_apply_flags(nightly)
    end = actions.add_parser("end", help="encerra um processo do Termux que não é serviço")
    end.add_argument("pid", type=int, choices=range(2, 2**22 + 1), metavar="PID")
    add_apply_flags(end)
    listing = actions.add_parser("list", help="serviços cadastrados e o estado de cada um")
    listing.add_argument("--json", action="store_true")
    logs = actions.add_parser("logs", help="fim do registro de um serviço")
    logs.add_argument("name")
    logs.add_argument("--lines", type=int, default=50, choices=range(1, 1001), metavar="1-1000")
    create = actions.add_parser("create", help="cadastra um programa seu como serviço")
    create.add_argument("name")
    create.add_argument("--dir", help="pasta em que o programa roda (padrão: HOME)")
    add_apply_flags(create)
    create.add_argument(
        "--exec",
        dest="program",
        nargs=argparse.REMAINDER,
        required=True,
        metavar="PROGRAMA ...",
        help="o programa e os argumentos dele; por último, porque leva tudo o que vier depois",
    )
    remove = actions.add_parser("remove", help="apaga o cadastro de um serviço criado pelo ryx")
    remove.add_argument("name")
    add_apply_flags(remove)
    for name in services.ACTIONS:
        item = actions.add_parser(name)
        item.add_argument("name")
        add_apply_flags(item)
    boot_actions = actions.add_parser(
        "boot", help="liga o servidor junto com o Android"
    ).add_subparsers(dest="boot_action", required=True)
    boot_actions.add_parser("status")
    for name in ("install", "remove"):
        add_apply_flags(boot_actions.add_parser(name))


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action == "status":
        code = report(ctx, sshd.run_checks(ctx))
        if ctx.platform.is_termux:
            ctx.out(f"para o Android não encerrar o servidor: {device.battery_tip()}")
        return code
    if args.action in services.ACTIONS:
        hosting.act(ctx, args.name, args.action, args.apply, args.yes)
        return 0
    handlers = {
        "setup": sshd.setup,
        "list": _list,
        "logs": _logs,
        "create": _create,
        "remove": _remove,
        "boot": _boot,
        "always": _always,
        "guard": _guard,
        "events": _events,
        "space": _space,
        "clean": _clean,
        "nightly": _nightly,
        "phone": _phone,
        "end": _end,
    }
    return handlers[args.action](ctx, args)
