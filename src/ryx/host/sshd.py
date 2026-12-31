"""O servidor SSH do celular: lê a configuração, confere o que está frouxo e fecha."""

from __future__ import annotations

import argparse
import glob
import os
import re
import shutil
import socket
import stat
from collections.abc import Callable
from pathlib import Path

from ryx.core.outcome import FAIL, OK, WARN, Check, UserError
from ryx.core.permissions import Risk, decide
from ryx.core.platform import run_status, run_text
from ryx.core.registry import Context
from ryx.core.state import write_atomic
from ryx.host import device, hosting, services

SERVICE_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
DIRECTIVE_RE = re.compile(r"\s*([A-Za-z][A-Za-z0-9]*)(?:\s*=\s*|\s+)(.*)")
MATCH_RELAXES = "match religa"  # chave interna: nenhuma diretiva do sshd tem espaço
PASSWORD_KEYS = ("passwordauthentication", "kbdinteractiveauthentication")
MAX_INCLUDE_DEPTH = 16  # o mesmo teto do sshd
MAX_CONFIG_BYTES = 1024 * 1024
TOKEN_RE = re.compile(r"\"[^\"]*\"|'[^']*'|\S+")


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
        if device.port_open(port, connect)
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


DROP_IN = "00-ryx.conf"  # a primeira ocorrência vale: o nome vem antes dos outros
HARDENING = """# Gerenciado pelo ryx (ryx server setup). Só entra quem tem chave.
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
MaxAuthTries 3
"""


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


def setup(
    ctx: Context,
    args: argparse.Namespace,
    runner: Callable[[list[str]], str | None] = run_text,
    status: services.Status = run_status,
) -> int:
    """Deixa o celular pronto para receber acesso: supervisor, senha desligada e sshd de pé."""
    unit = hosting.runit(ctx, status)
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
    outside = sshd.state != services.RUNNING and device.port_open(port)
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
    setup(ctx, argparse.Namespace(apply=True, yes=True))
