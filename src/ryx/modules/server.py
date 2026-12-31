"""O celular como servidor: estado do sshd e serviços da pessoa no runit do Termux (ADR-0014)."""

from __future__ import annotations

import argparse
import functools
import glob
import json
import os
import re
import shlex
import shutil
import socket
import stat
import struct
import sys
import time
from collections.abc import Callable
from pathlib import Path

import ryx
from ryx.core.locks import LockBusy, exclusive
from ryx.core.logger import redact
from ryx.core.outcome import FAIL, OK, WARN, Check, UserError, add_apply_flags, report
from ryx.core.permissions import Risk, decide, inside
from ryx.core.platform import run_status, run_text
from ryx.core.registry import Context, ModuleSpec
from ryx.core.text import printable
from ryx.host import boot, phones, services
from ryx.modules.shell import write_atomic

SPEC = ModuleSpec(
    "server", "Servidor no celular: SSH, serviços seus, registro e início com o aparelho"
)
SERVICE_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
CONNECT_TIMEOUT_S = 1.0
DIRECTIVE_RE = re.compile(r"\s*([A-Za-z][A-Za-z0-9]*)(?:\s*=\s*|\s+)(.*)")
MATCH_RELAXES = "match religa"  # chave interna: nenhuma diretiva do sshd tem espaço
PASSWORD_KEYS = ("passwordauthentication", "kbdinteractiveauthentication")
MAX_INCLUDE_DEPTH = 16  # o mesmo teto do sshd
MAX_CONFIG_BYTES = 1024 * 1024
TOKEN_RE = re.compile(r"\"[^\"]*\"|'[^']*'|\S+")


def port_open(port: int, connect: Callable[..., object] = socket.create_connection) -> bool:
    try:
        conn = connect(("127.0.0.1", port), timeout=CONNECT_TIMEOUT_S)
    except OSError:
        return False
    close = getattr(conn, "close", None)
    if close:
        close()
    return True


def service_check(
    name: str,
    prefix: Path | None,
    which: Callable[[str], str | None] = shutil.which,
    runner: Callable[[list[str]], str | None] = run_text,
) -> Check:
    if not SERVICE_RE.fullmatch(name):
        raise UserError(f"nome de serviço inválido: {name!r}")
    label = f"serviço {name}"
    if which("sv") is None:
        return Check(label, WARN, "sv (runit) não encontrado", "pkg install termux-services")
    command = ["sv", "status", name]
    if prefix is not None and not os.environ.get("SVDIR"):
        # sessão SSH sem login não traz o SVDIR; sem ele o sv não acha nenhum serviço
        command = ["env", f"SVDIR={prefix / 'var' / 'service'}", *command]
    out = runner(command)
    if out is None:
        known = prefix is not None and (prefix / "var" / "service" / name).exists()
        if known:
            return Check(
                label,
                WARN,
                "sv não respondeu",
                "confira com: export SVDIR=$PREFIX/var/service; sv status " + name,
            )
        return Check(label, WARN, "serviço não cadastrado", f"sv-enable {name}")
    if out.startswith("run:"):
        return Check(label, OK, out)
    return Check(label, WARN, out, f"sv up {name}")


def _directive(line: str) -> tuple[str, list[str]] | None:
    """(nome, valores) como o sshd lê: aceita `=`, tira aspas e para no comentário."""
    match = DIRECTIVE_RE.match(line)
    if match is None:
        return None
    values = []
    for token in TOKEN_RE.findall(match[2]):
        if token.startswith("#"):
            break
        values.append(token.strip("\"'"))
    key = match[1].lower()
    # Nome antigo da mesma opção.
    key = "kbdinteractiveauthentication" if key == "challengeresponseauthentication" else key
    return (key, values) if values else None


def _first_wins(
    lines: list[str], settings: dict[str, str], main: Path | None = None, depth: int = 0
) -> None:
    """A primeira ocorrência vale, menos ListenAddress (junta todas).

    `Match` vale até o fim do arquivo em que está, e só ele para. Com `main`, segue `Include`.
    """
    for raw in lines:
        found = _directive(raw)
        if found is None:
            continue
        key, value = found[0], " ".join(found[1])
        if key == "match":
            return
        if key == "include" and main is not None:
            for path in _include_files(main, found[1]) if depth < MAX_INCLUDE_DEPTH else []:
                try:
                    included = _read_config(path)
                except OSError:
                    continue
                _first_wins(included, settings, main, depth + 1)
        elif key == "listenaddress":
            settings["listenaddress"] = f"{settings.get('listenaddress', '')} {value}".strip()
        else:
            settings.setdefault(key, value)


def _read_config(path: Path) -> list[str]:
    """Só arquivo comum e pequeno: FIFO ou dispositivo num `Include` travaria o doctor."""
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_CONFIG_BYTES:
        raise OSError(f"{path}: não é arquivo comum, ou é grande demais")
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def _include_files(main: Path, patterns: list[str]) -> list[Path]:
    found: list[Path] = []
    for pattern in patterns:
        base = Path(pattern) if Path(pattern).is_absolute() else main.parent / pattern
        try:
            found.extend(sorted(Path(m) for m in glob.glob(str(base))))
        except (OSError, ValueError):
            continue
    return found


def _match_password(path: Path, main: Path, inside: bool = False, depth: int = 0) -> bool:
    """Algum bloco `Match` religa a senha? O `sshd -T` só mostra a parte global."""
    if depth > MAX_INCLUDE_DEPTH:
        return False
    try:
        lines = _read_config(path)
    except OSError:
        return False
    for line in lines:
        key, values = _directive(line) or ("", [])
        if key == "match":
            inside = True
        elif key == "include":
            files = _include_files(main, values)  # o sshd sempre parte da pasta do principal
            if any(_match_password(item, main, inside, depth + 1) for item in files):
                return True
        elif inside and key in PASSWORD_KEYS and values[0].lower() != "no":
            return True
    return False


def read_sshd_settings(
    prefix: Path | None, runner: Callable[[list[str]], str | None] = run_text
) -> dict[str, str] | None:
    """Config efetiva do sshd: `sshd -T` e, se não der, os arquivos.

    Nos arquivos, a primeira ocorrência vale. `Match` não vira global: se algum bloco religa a
    senha, sai em `MATCH_RELAXES`. Só leitura.
    """
    settings = _global_settings(prefix, runner)
    etc = (prefix or Path("/")) / "etc" / "ssh" / "sshd_config"
    if settings is not None and _match_password(etc, etc):
        settings[MATCH_RELAXES] = "yes"
    return settings


def _global_settings(
    prefix: Path | None, runner: Callable[[list[str]], str | None]
) -> dict[str, str] | None:
    settings: dict[str, str] = {}
    _first_wins((runner(["sshd", "-T"]) or "").splitlines(), settings)
    if "passwordauthentication" in settings:
        return settings
    settings = {}
    if prefix is None:
        return None
    main = prefix / "etc" / "ssh" / "sshd_config"
    try:
        lines = main.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    _first_wins(lines, settings, main)
    return settings or None


def _listens_everywhere(addresses: str | None) -> bool:
    """Qualquer ListenAddress amplo (ou nenhum) conta como escuta em todas as interfaces."""
    if not addresses:
        return True
    for address in addresses.split():
        host = (
            address.split("]")[0] + "]"
            if address.startswith("[")
            else address.rsplit(":", 1)[0]
            if address.count(":") == 1
            else address
        )
        # Só compara texto da config do sshd para avisar; nada aqui abre socket.
        if host in ("0.0.0.0", "[::]", "::", "*", ""):  # noqa: S104
            return True
    return False


def sshd_config_checks(settings: dict[str, str] | None, home: Path) -> list[Check]:
    """Avisa (nunca muda) sobre senha, interfaces e chaves do sshd (ameaça M8, achado F7)."""
    if settings is None:
        return [
            Check(
                "sshd config",
                WARN,
                "NÃO VERIFICADO: não consegui ler a config do sshd",
                "rode: sshd -T",
            )
        ]
    keys_file = home / ".ssh" / "authorized_keys"
    try:
        keys = [
            ln
            for ln in keys_file.read_text(encoding="utf-8", errors="replace").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
    except OSError:
        keys = []
    checks = []
    # Só o "no" desliga; o que não se entende conta como ligado. Sem a linha, os dois são "yes".
    keyboard = settings.get("kbdinteractiveauthentication", "yes").lower() != "no"
    pam = settings.get("usepam", "no").lower() != "no"
    if settings.get("passwordauthentication", "yes").lower() != "no":
        checks.append(
            Check(
                "sshd senha",
                WARN,
                "login por senha ligado",
                "depois de testar a chave, ponha PasswordAuthentication no na config do sshd",
            )
        )
    elif keyboard and pam:
        checks.append(
            Check(
                "sshd senha",
                WARN,
                "a senha ainda pode entrar pelo teclado interativo (UsePAM ligado)",
                "ponha KbdInteractiveAuthentication no na config do sshd",
            )
        )
    elif MATCH_RELAXES in settings:
        checks.append(
            Check(
                "sshd senha",
                WARN,
                "desligada no geral, mas um bloco Match religa a senha",
                "confira os blocos Match da config do sshd",
            )
        )
    else:
        checks.append(Check("sshd senha", OK, "login por senha desligado"))
    if _listens_everywhere(settings.get("listenaddress")):
        checks.append(
            Check(
                "sshd escuta",
                WARN,
                "escuta em todas as interfaces",
                "em rede de terceiros, prefira um túnel; ListenAddress limita",
            )
        )
    else:
        checks.append(Check("sshd escuta", OK, f"escuta em {settings['listenaddress']}"))
    if keys:
        checks.append(Check("sshd chaves", OK, f"{len(keys)} chave(s) autorizada(s)"))
    else:
        checks.append(
            Check(
                "sshd chaves",
                WARN,
                "nenhuma chave em ~/.ssh/authorized_keys",
                "copie a chave pública antes de desligar a senha",
            )
        )
    return checks


def run_checks(
    ctx: Context,
    connect: Callable[..., object] = socket.create_connection,
    which: Callable[[str], str | None] = shutil.which,
    runner: Callable[[list[str]], str | None] = run_text,
    sshd_settings: Callable[[], dict[str, str] | None] | None = None,
) -> list[Check]:
    if not ctx.platform.is_termux:
        return [Check("ambiente", WARN, "fora do Termux; nada para checar", "rode no aparelho")]
    port = ctx.config.get("server", "ssh_port")
    checks = [
        Check("sshd", OK, f"escutando na porta {port}")
        if port_open(port, connect)
        else Check("sshd", FAIL, f"nada escutando na porta {port}", "inicie com: sshd")
    ]
    prefix = Path(ctx.platform.prefix) if ctx.platform.prefix else None
    settings = sshd_settings() if sshd_settings else read_sshd_settings(prefix, runner)
    checks.extend(sshd_config_checks(settings, ctx.paths.home))
    for name in ctx.config.get("server", "services"):
        checks.append(service_check(name, prefix, which, runner))
    lock = which("termux-wake-lock")
    checks.append(
        Check("wake-lock", OK, "comando disponível")
        if lock
        else Check("wake-lock", WARN, "termux-wake-lock ausente", "pkg install termux-api")
    )
    return checks


# ---- serviços da pessoa -------------------------------------------------------------------------

DROP_IN = "00-ryx.conf"  # a primeira ocorrência vale: o nome vem antes dos outros
HARDENING = """# Gerenciado pelo ryx (ryx server setup). Só entra quem tem chave.
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
MaxAuthTries 3
"""
STATE_TEXT = {
    services.RUNNING: "rodando",
    services.STOPPED: "parado",
    services.FAILING: "caindo e religando",
    services.UNKNOWN: "desconhecido",
}
DONE_TEXT = {
    "start": "ligado",
    "stop": "parado",
    "restart": "religado",
    "enable": "vai ligar junto com o supervisor",
    "disable": "não liga mais sozinho",
}


def runit(ctx: Context, status: services.Status = run_status) -> services.Runit:
    if not ctx.platform.is_termux or not ctx.platform.prefix:
        raise UserError("serviços só existem no Termux")
    return services.Runit(Path(ctx.platform.prefix), status)


def action_warning(name: str, action: str, enabled: bool) -> str | None:
    """O efeito que a pessoa pode não esperar."""
    if name == "sshd" and action in ("stop", "disable"):
        return "sem o sshd ninguém entra por SSH, nem os outros nós do mesh"
    if name == "sshd" and action == "restart":
        return "quem está conectado continua; conexão nova espera alguns segundos"
    if action == "stop" and enabled:
        return "ele volta quando o supervisor ligar de novo; para evitar, tire o 'liga sozinho'"
    return None


def act(ctx: Context, name: str, action: str, apply: bool, yes: bool) -> bool:
    """Usada pela CLI e pelo painel: a mesma conferência e o mesmo `decide`. True se gravou."""
    unit = runit(ctx)
    unit.require()
    before = unit.info(name)
    warning = action_warning(name, action, before.enabled)
    decision = decide(Risk.SENSITIVE, apply, yes)
    if not decision.execute:
        ctx.out(f"[simulação] {action} {name}, hoje {STATE_TEXT[before.state]} ({decision.reason})")
        if warning:
            ctx.out(f"atenção: {warning}")
        return False
    after = unit.act(name, action)
    ctx.logger.info("serviço %s: %s", name, action)
    now = f" (agora {STATE_TEXT[after.state]})" if action in ("enable", "disable") else ""
    ctx.out(f"{name}: {DONE_TEXT[action]}{now}")
    if warning:
        ctx.out(f"atenção: {warning}")
    return True


def _list(ctx: Context, args: argparse.Namespace) -> int:
    unit = runit(ctx)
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
    lines = runit(ctx).tail(args.name, args.lines)
    if lines is None:
        ctx.out(f"{args.name} ainda não gravou registro")
        return 0
    for line in lines:
        ctx.out(redact(printable(redact(line), 2000)))
    return 0


def _create(ctx: Context, args: argparse.Namespace) -> int:
    unit = runit(ctx)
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


def host(
    ctx: Context,
    name: str,
    command: list[str],
    folder: Path,
    apply: bool,
    yes: bool,
    notes: list[str],
) -> bool:
    """Cadastra se faltar, liga e deixa ligando sozinho. Para os comandos escritos no ryx.

    True se ficou no ar. Serviço com esse nome que o ryx não criou não é tocado.
    """
    unit = runit(ctx)
    unit.require()
    exists = name in unit.names()
    if exists and not unit.managed(name):
        raise UserError(f"já existe um serviço {name} que não é do ryx; não mexo nele")
    if exists:
        state = unit.info(name)
        if state.state == services.RUNNING and state.enabled:
            ctx.out(f"{name}: já está no ar e liga sozinho")
            return True
    else:
        command = unit.prepare(name, command, folder if folder.is_dir() else ctx.paths.home)
    decision = decide(Risk.SENSITIVE, apply, yes)
    if not decision.execute:
        ctx.out(f"[simulação] pôr {name} no ar ({decision.reason}):")
        if not exists:
            ctx.out(f"  programa: {shlex.join(command)}")
            ctx.out(f"  pasta: {folder}")
        ctx.out("  sobe agora, volta sozinho se cair e liga junto com o supervisor")
        for note in notes:
            ctx.out(f"  {note}")
        return False
    if not exists:
        unit.create(name, command, folder)
    unit.act(name, "start")
    unit.act(name, "enable")
    ctx.logger.info("serviço %s no ar", name)
    ctx.out(f"{name}: no ar, e volta sozinho se cair")
    return True


def own_command(*args: str) -> list[str]:
    """Este mesmo ryx, para rodar como serviço: o do PATH pode ser de outra versão."""
    source = str(Path(ryx.__file__).resolve().parents[1])
    kept = [f"{key}={os.environ[key]}" for key in ("RYX_HOME",) if os.environ.get(key)]
    return ["env", f"PYTHONPATH={source}", *kept, sys.executable, "-P", "-m", "ryx", *args]


def _remove(ctx: Context, args: argparse.Namespace) -> int:
    unit = runit(ctx)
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


def _password_off(settings: dict[str, str] | None, home: Path) -> bool:
    found = {check.name: check.status for check in sshd_config_checks(settings, home)}
    return found.get("sshd senha") == OK


def _harden(prefix: Path, home: Path, runner: Callable[[list[str]], str | None]) -> None:
    """Grava, pergunta ao sshd se a config vale e volta atrás se não valer."""
    path = prefix / "etc" / "ssh" / "sshd_config.d" / DROP_IN
    if path.is_symlink() or (path.exists() and path.read_text("utf-8", "replace") != HARDENING):
        raise UserError(f"{path} já existe e não é do ryx; confira à mão")
    existed = path.exists()
    write_atomic(path, HARDENING)
    settings = read_sshd_settings(prefix, runner)
    if runner(["sshd", "-t"]) is None or not _password_off(settings, home):
        if not existed:
            path.unlink(missing_ok=True)
        raise UserError("o sshd não aceitou a proteção; desfiz a mudança. Confira com: sshd -t")


def _setup(
    ctx: Context,
    args: argparse.Namespace,
    runner: Callable[[list[str]], str | None] = run_text,
    status: services.Status = run_status,
) -> int:
    """Deixa o celular pronto para receber acesso: supervisor, senha desligada e sshd de pé."""
    unit = runit(ctx, status)
    home = ctx.paths.home
    if shutil.which("sshd") is None:
        raise UserError("falta o servidor SSH; instale com: pkg install openssh")
    unit.require()
    keys = {check.name: check for check in sshd_config_checks({}, home)}["sshd chaves"]
    if keys.status != OK:
        raise UserError(
            "nenhuma chave em ~/.ssh/authorized_keys: desligar a senha agora trancaria você para "
            "fora. No outro aparelho rode: ssh-copy-id -p 8022 ENDEREÇO_DESTE"
        )
    hardened = _password_off(read_sshd_settings(unit.prefix, runner), home)
    sshd = unit.info("sshd")
    port = ctx.config.get("server", "ssh_port")
    # sshd de pé fora do supervisor (aberto à mão): ligar outro brigaria pela porta.
    outside = sshd.state != services.RUNNING and port_open(port)
    steps = []
    if not hardened:
        steps.append(f"desligar login por senha no SSH ({DROP_IN}); entra só quem tem chave")
    if not sshd.enabled:
        steps.append("ligar o sshd sempre que o supervisor ligar")
    if sshd.state != services.RUNNING and not outside:
        steps.append(f"ligar o sshd agora, na porta {port}, para a rede em que o aparelho estiver")
    elif not hardened and sshd.state == services.RUNNING:
        steps.append("religar o sshd para valer a config nova")
    if outside:
        ctx.out(
            "o sshd já está de pé, mas fora do supervisor; ele passa a mandar no próximo início"
        )
    if not steps:
        ctx.out("nada a fazer: SSH só com chave e sshd no supervisor")
        return 0
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] preparar o servidor ({decision.reason}):")
        for step in steps:
            ctx.out(f"  - {step}")
        return 0
    if not hardened:
        _harden(unit.prefix, home, runner)
    if not sshd.enabled:
        unit.act("sshd", "enable")
    if sshd.state != services.RUNNING and not outside:
        unit.act("sshd", "start")
    elif not hardened and sshd.state == services.RUNNING:
        unit.act("sshd", "restart")
    for step in steps:
        ctx.out(f"feito: {step}")
    ctx.logger.info("servidor preparado")
    return 0


def receive(ctx: Context) -> None:
    """Quem acabou de aceitar um aparelho na rede já disse sim: SSH só com chave e sshd de pé."""
    _setup(ctx, argparse.Namespace(apply=True, yes=True))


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
    unit = runit(ctx)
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
    from ryx.host import always

    unit = runit(ctx)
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
    from ryx.host import always, guard

    try:
        with exclusive(guard.lock_path(ctx.paths), 3.0):
            ctx.out("guarda no ar; Ctrl-C encerra")
            sys.stdout.flush()
            guard.Guard(ctx.paths, always.eyes(ctx), ctx.logger).run()
    except LockBusy:
        raise UserError("a guarda já está rodando neste aparelho") from None
    return 0


def _events(ctx: Context, args: argparse.Namespace) -> int:
    from ryx.host import always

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

    unit = runit(ctx)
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


# Economia de bateria muda de nome por fabricante. É orientação, não medida.
@functools.lru_cache(maxsize=8)  # o fabricante não muda, e cada consulta abre um processo
def battery_tip(runner: Callable[[list[str]], str | None] = run_text) -> str:
    return phones.tip(runner(["getprop", "ro.product.manufacturer"]))


# O Android nega a lista de interfaces a um app, mas responde o endereço de um nome conhecido.
MOBILE = tuple(f"{kind}{n}" for kind in ("rmnet", "rmnet_data", "ccmni") for n in range(8))
LOCAL = ("wlan0", "wlan1", "swlan0", "ap0", "eth0", "rndis0")


def interface_address(name: str) -> str | None:
    try:
        import fcntl

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            asked = struct.pack("256s", name.encode("ascii"))
            return socket.inet_ntoa(fcntl.ioctl(sock, 0x8915, asked)[20:24])  # SIOCGIFADDR
    except (ImportError, OSError):
        return None


def network(ask: Callable[[str], str | None] = interface_address) -> tuple[str | None, bool]:
    """Endereço em que outro aparelho da rede entra, e se só há dados móveis.

    O endereço da operadora fica de fora: ela não deixa ninguém entrar por ele.
    """
    found = lan_address()
    if found is None or found not in map(ask, MOBILE):
        return found, False
    near = next(filter(None, map(ask, LOCAL)), None)  # roteando o Wi-Fi com os dados ligados
    return near, near is None


def lan_address() -> str | None:
    """IP da rota de saída. `connect` em UDP só escolhe a rota: nenhum pacote sai."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))  # endereço reservado para documentação
            found = sock.getsockname()[0]
    except OSError:
        return None
    return None if found.startswith(("127.", "0.")) else found


def login_name() -> str | None:
    try:
        import pwd

        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, AttributeError):
        return None


def uptime_s() -> int | None:
    """Desde que o aparelho ligou, contando o tempo dormindo. Funciona onde /proc é fechado."""
    clock = getattr(time, "CLOCK_BOOTTIME", None)
    return int(time.clock_gettime(clock)) if clock is not None else None


def load_percent(path: Path = Path("/proc/loadavg")) -> int | None:
    """Carga do último minuto sobre os núcleos. O Android novo nega a leitura: fica None."""
    try:
        load = float(path.read_text(encoding="ascii").split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return round(100 * load / (os.cpu_count() or 1))


def disk_total_mb(folder: Path) -> int | None:
    try:
        return shutil.disk_usage(folder).total // (1024 * 1024)
    except OSError:
        return None


def overview(ctx: Context) -> dict[str, object]:
    """O servidor de relance, para o painel. O que não deu para medir sai como None."""
    port = ctx.config.get("server", "ssh_port")
    address, mobile_only = network()
    found: dict[str, object] = {
        "supported": ctx.platform.is_termux,
        "installed": False,
        "supervisor": None,
        "services": [],
        "uptime_s": uptime_s(),
        "load_percent": load_percent(),
        "cores": os.cpu_count(),
        "disk_total_mb": disk_total_mb(ctx.paths.home),
        "address": address,
        "mobile_only": mobile_only,
        "user": login_name(),
        "ssh_port": port,
        "boot": boot.starter(ctx.paths.home) is not None,
        "tip": None,
        "always": None,
    }
    if not ctx.platform.is_termux:
        return found
    unit = runit(ctx)
    found["installed"], found["tip"] = unit.installed, battery_tip()
    if unit.installed:
        items = unit.list()
        found["services"] = [{**item.as_dict(), "warnings": _warnings(item)} for item in items]
        found["supervisor"] = (
            any(item.state != services.UNKNOWN for item in items) if items else None
        )
    from ryx.host import always

    found["always"] = always.overview(ctx, unit)
    return found


def _warnings(item: services.ServiceInfo) -> dict[str, str]:
    asked = {action: action_warning(item.name, action, item.enabled) for action in services.ACTIONS}
    return {action: text for action, text in asked.items() if text}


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
        code = report(ctx, run_checks(ctx))
        if ctx.platform.is_termux:
            ctx.out(f"para o Android não encerrar o servidor: {battery_tip()}")
        return code
    if args.action in services.ACTIONS:
        act(ctx, args.name, args.action, args.apply, args.yes)
        return 0
    handlers = {
        "setup": _setup,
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
