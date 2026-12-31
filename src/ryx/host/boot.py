"""Início opcional no boot do Android, pelo app Termux:Boot.

Dois scripts possíveis em `~/.termux/boot/`, nenhum instalado sozinho: `ryx-tasks` roda a fila uma
vez e termina (ADR-0010); `ryx-server` segura o aparelho acordado e liga o supervisor de serviços
(ADR-0014). O arquivo leva o próprio SHA-256: o ryx só troca ou apaga o que ele mesmo escreveu e
ninguém mexeu depois.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
from collections.abc import Mapping
from pathlib import Path

from ryx.core.permissions import inside

SEAL = "# ryx-sha256: "
MISSING, MANAGED, FOREIGN = "não instalado", "instalado", "não é do ryx, ou mudou depois"
MAX_BYTES = 16 * 1024
# No boot estas variáveis não existem; sem elas o ryx olharia outra fila.
KEPT = ("RYX_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")


TASKS, SERVER = "ryx-tasks", "ryx-server"


def boot_file(home: Path, name: str = TASKS) -> Path:
    return home / ".termux" / "boot" / name


def command(prefix: str) -> list[str]:
    """`-P`: a pasta atual não entra no caminho de importação. `python3` sobrevive a atualização."""
    return [f"{prefix}/bin/python3", "-P", "-m", "ryx"]


def render(prefix: str, env: Mapping[str, str]) -> str:
    lines = [
        "# Gerenciado pelo ryx. Para tirar: ryx automation boot remove --apply",
        "# Roda uma vez depois de ligar: retoma as tarefas interrompidas e termina.",
    ]
    for name in KEPT:
        if env.get(name):
            lines.append(f"export {name}={shlex.quote(os.path.abspath(env[name]))}")
    lines.append(f"exec {shlex.join(command(prefix))} tasks run --apply")
    return _seal(prefix, lines)


def render_server(prefix: str) -> str:
    """Caminho completo em tudo: no boot não há perfil de shell carregado."""
    return _seal(
        prefix,
        [
            "# Gerenciado pelo ryx. Para tirar: ryx server boot remove --apply",
            "# Liga o supervisor, que sobe os serviços marcados para ligar sozinhos.",
            f"export PREFIX={shlex.quote(prefix)}",
            'export PATH="$PREFIX/bin" SVDIR="$PREFIX/var/service" LOGDIR="$PREFIX/var/log"',
            "command -v termux-wake-lock >/dev/null && termux-wake-lock",
            "exec service-daemon start",
        ],
    )


# O que, num script da pessoa, também acorda o supervisor. Carregar o profile é a receita do Termux.
STARTS_RE = re.compile(r"\brunsvdir\b|service-daemon\s+start|start-services|/etc/profile(?![\w./])")


def starter(home: Path) -> Path | None:
    """O script que liga os serviços no boot, seja do ryx ou da pessoa; None se nenhum liga."""
    folder = home / ".termux" / "boot"
    try:
        scripts = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))
    except OSError:
        return None
    for path in scripts:
        try:
            with path.open("rb") as handle:
                text = handle.read(MAX_BYTES).decode("utf-8", "replace")
        except OSError:
            continue
        code = (line for line in text.splitlines() if not line.lstrip().startswith("#"))
        if any(STARTS_RE.search(line) for line in code):
            return path
    return None


def _seal(prefix: str, lines: list[str]) -> str:
    body = "\n".join(lines) + "\n"
    return f"#!{prefix}/bin/sh\n{SEAL}{_digest(body)}\n{body}"


def _digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def inspect(home: Path, name: str = TASKS) -> str:
    """O que está no lugar do script. Link, pasta e arquivo alterado contam como de outra pessoa."""
    path = boot_file(home, name)
    if not path.is_symlink() and not path.exists():
        return MISSING
    if path.is_symlink() or not path.is_file() or not inside(home, path):
        return FOREIGN
    try:
        with path.open("rb") as handle:
            text = handle.read(MAX_BYTES).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return FOREIGN
    head, _, rest = text.partition("\n")
    seal, _, body = rest.partition("\n")
    return MANAGED if head.startswith("#!") and seal == SEAL + _digest(body) else FOREIGN
