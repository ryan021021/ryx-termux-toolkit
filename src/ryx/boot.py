"""Início opcional no boot do Android, pelo app Termux:Boot.

Um script só, em `~/.termux/boot/`, que roda a fila uma vez e termina. Nunca é instalado sozinho,
não segura o aparelho acordado e não deixa nada rodando. O arquivo leva o próprio SHA-256: o ryx só
troca ou apaga o que ele mesmo escreveu e ninguém mexeu depois.
"""

from __future__ import annotations

import hashlib
import os
import shlex
from collections.abc import Mapping
from pathlib import Path

from ryx.permissions import inside

SEAL = "# ryx-sha256: "
MISSING, MANAGED, FOREIGN = "não instalado", "instalado", "não é do ryx, ou mudou depois"
MAX_BYTES = 16 * 1024
# No boot estas variáveis não existem; sem elas o ryx olharia outra fila.
KEPT = ("RYX_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")


def boot_file(home: Path) -> Path:
    return home / ".termux" / "boot" / "ryx-tasks"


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
    body = "\n".join(lines) + "\n"
    return f"#!{prefix}/bin/sh\n{SEAL}{_digest(body)}\n{body}"


def _digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def inspect(home: Path) -> str:
    """O que está no lugar do script. Link, pasta e arquivo alterado contam como de outra pessoa."""
    path = boot_file(home)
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
