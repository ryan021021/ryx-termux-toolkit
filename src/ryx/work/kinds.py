"""Os tipos de tarefa que a fila aceita. Tipo novo: uma função que confere, uma que faz e uma linha
em `KINDS`.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import stat
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from ryx.core import config
from ryx.core.permissions import inside, safe_relative
from ryx.core.text import printable
from ryx.work.scheduler import LIGHT, Requirements

MAX_CHECKSUM_BYTES = 16 * 1024 * 1024
CHUNK_BYTES = 64 * 1024
MAX_TEXT_BYTES = 8 * 1024  # medido no JSON que viaja, não no arquivo
MAX_LINE = 1000  # uma linha de tarefa no terminal
# Repetir não muda: nome que não cabe no sistema de arquivos ou link em círculo.
FINAL_ERRNOS = (errno.ENAMETOOLONG, errno.ELOOP)


class TaskError(RuntimeError):
    """Erro que o usuário resolve.

    Tipo desconhecido, argumento inválido, transição recusada ou fila ocupada.
    """


@dataclass(frozen=True)
class Kind:
    """Tarefa embutida e fechada.

    `check_args` valida a entrada; `execute` roda com a raiz permitida. Só tipo com `read_only`
    pode vir de outro nó: a entrega é pelo menos uma vez, e repetir leitura não muda nada.
    `from_path` monta os argumentos a partir do caminho dado na linha de comando. `portable` diz que
    a entrada vai inteira nos argumentos, então o agendador pode escolher onde rodar.
    """

    name: str
    max_attempts: int
    max_runtime_seconds: int
    check_args: Callable[[Mapping[str, Any]], dict[str, Any]]
    execute: Callable[[Path, Mapping[str, Any]], dict[str, Any]]
    read_only: bool = False
    from_path: Callable[[Path, str], dict[str, Any]] = lambda _root, raw: {"path": raw}
    portable: bool = False
    needs: Requirements = Requirements()


def _relative(kind: str, raw: object) -> str:
    if not isinstance(raw, str):
        raise TaskError(f"{kind}: 'path' precisa ser texto (caminho relativo à pasta de config)")
    try:
        # Controle, escape de terminal e surrogate solto param aqui; o nome vai para a tela.
        if not raw.isprintable():
            raise ValueError("caminho com caractere não imprimível")
        rel = safe_relative(raw)
    except ValueError as exc:
        raise TaskError(f"{kind}: {exc}") from exc
    return rel.as_posix()


def _check_checksum_args(args: Mapping[str, Any]) -> dict[str, Any]:
    return {"path": _relative("checksum", args.get("path"))}


def _open_regular(path: Path) -> IO[bytes]:
    """Abre sem seguir link nem esperar FIFO, se trocarem o arquivo depois da conferência."""
    flags = os.O_RDONLY
    for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_BINARY", "O_CLOEXEC"):
        flags |= getattr(os, name, 0)
    handle = os.fdopen(os.open(path, flags), "rb")
    if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
        handle.close()
        raise TaskError("checksum: não é um arquivo comum")
    return handle


def _execute_checksum(root: Path, args: Mapping[str, Any]) -> dict[str, Any]:
    target = root / str(args["path"])
    # Confere no momento da leitura: symlink criado depois da submissão não pode escapar da raiz.
    if not inside(root, target):
        raise TaskError(f"checksum: fora da raiz permitida: {args['path']}")
    if not target.is_file():
        raise TaskError(f"checksum: não é um arquivo existente: {args['path']}")
    digest = hashlib.sha256()
    total = 0
    with _open_regular(target.resolve()) as handle:
        if os.fstat(handle.fileno()).st_size > MAX_CHECKSUM_BYTES:
            limit = MAX_CHECKSUM_BYTES // (1024 * 1024)
            raise TaskError(f"checksum: arquivo maior que {limit} MiB")
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            total += len(chunk)
            if total > MAX_CHECKSUM_BYTES:
                raise TaskError("checksum: arquivo cresceu durante a leitura")
            digest.update(chunk)
    return {"path": args["path"], "bytes": total, "sha256": digest.hexdigest()}


def _read_config_text(root: Path, raw: str) -> dict[str, Any]:
    rel = _relative("validate-config", raw)
    target = root / rel
    if not inside(root, target) or not target.is_file():
        raise TaskError(f"não é um arquivo da pasta de config: {rel}")
    try:
        with target.open("rb") as handle:
            text = handle.read(MAX_TEXT_BYTES + 1).decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise TaskError(f"não consegui ler {rel}: {exc}") from exc
    return _check_text_args({"text": text})


def _check_text_args(args: Mapping[str, Any]) -> dict[str, Any]:
    text = args.get("text")
    if not isinstance(text, str):
        raise TaskError("validate-config: 'text' precisa ser texto")
    if len(json.dumps(text)) > MAX_TEXT_BYTES:
        raise TaskError(f"validate-config: conteúdo maior que {MAX_TEXT_BYTES // 1024} KiB")
    return {"text": text}


def _execute_validate_config(_root: Path, args: Mapping[str, Any]) -> dict[str, Any]:
    """Diz se o texto é uma config válida do ryx. Config errada é resultado, não falha."""
    try:
        errors = config.validate(tomllib.loads(args["text"]))
    except (ValueError, RecursionError) as exc:
        errors = [f"TOML inválido ({exc})"]
    return {"valid": not errors, "errors": len(errors), "first_error": errors[0] if errors else ""}


def describe_args(args: Mapping[str, Any]) -> str:
    """Uma linha sobre a entrada, sem despejar o conteúdo."""
    if isinstance(args.get("text"), str):
        return f"texto de {len(args['text'])} caracteres"
    return printable(args.get("path", ""))


KINDS: dict[str, Kind] = {
    "checksum": Kind(
        "checksum",
        max_attempts=2,
        max_runtime_seconds=60,
        check_args=_check_checksum_args,
        execute=_execute_checksum,
        read_only=True,
        needs=Requirements(LIGHT, min_memory_mb=32),
    ),
    "validate-config": Kind(
        "validate-config",
        max_attempts=2,
        max_runtime_seconds=30,
        check_args=_check_text_args,
        execute=_execute_validate_config,
        read_only=True,
        from_path=_read_config_text,
        portable=True,
        needs=Requirements(LIGHT, min_memory_mb=32),
    ),
}
