"""Monta o Kraken do computador num arquivo só, sem instalar nada: `dist/kraken-pc.zip`.

    python scripts/montar_pc.py [--saida ARQ]

Dentro vão `kraken-pc.pyzw` (o programa, em Python puro), `Kraken.cmd` para o Windows e `kraken.sh`
para o Linux. O computador precisa ter Python 3.11 ou mais novo, com tkinter, e o cliente `ssh`.
Os arquivos saem do último commit, com data fixa: o mesmo commit dá sempre o mesmo pacote.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "dist" / "kraken-pc.zip"
WHEN = (2026, 1, 1, 0, 0, 0)
START = '''"""Entrada do Kraken no computador."""

import sys

if sys.version_info < (3, 11):
    raise SystemExit("o Kraken precisa do Python 3.11 ou mais novo")

from ryx.remote_window import launch

sys.exit(launch(sys.argv[1:]))
'''
WINDOWS = """@echo off
setlocal
set "AQUI=%~dp0"
where pyw >nul 2>nul && (start "" pyw -3 "%AQUI%kraken-pc.pyzw" & exit /b 0)
where pythonw >nul 2>nul && (start "" pythonw "%AQUI%kraken-pc.pyzw" & exit /b 0)
echo Falta o Python. Instale o Python 3.11 ou mais novo em python.org ou na Microsoft Store,
echo e abra este arquivo de novo.
pause
exit /b 1
"""
LINUX = """#!/bin/sh
# Abre o Kraken do computador. Precisa de python3 com tkinter e do cliente ssh.
exec python3 "$(dirname "$0")/kraken-pc.pyzw" "$@"
"""


def sources(commit: str) -> dict[str, bytes]:
    """Os arquivos de `src/ryx` no commit, sem o que estiver solto na pasta de trabalho."""
    done = subprocess.run(  # noqa: S603
        ["git", "archive", "--format=tar", commit, "src/ryx"],  # noqa: S607
        cwd=REPO, capture_output=True, timeout=60, check=False,
    )  # fmt: skip
    if done.returncode:
        raise SystemExit(f"erro: git archive falhou: {done.stderr.decode(errors='replace')[:300]}")
    found = {}
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        for item in archive.getmembers():
            if item.isfile() and (body := archive.extractfile(item)) is not None:
                found[item.name.removeprefix("src/")] = body.read()
    return found


def pack(files: dict[str, tuple[bytes, int]]) -> bytes:
    """Zip com ordem, data e modo fixos."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, (body, mode) in sorted(files.items()):
            item = zipfile.ZipInfo(name, WHEN)
            item.create_system, item.external_attr = 3, mode << 16
            item.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(item, body)
    return out.getvalue()


def build(commit: str = "HEAD") -> bytes:
    inside = {name: (body, 0o644) for name, body in sources(commit).items()}
    inside["__main__.py"] = START.encode(), 0o644
    program = b"#!/usr/bin/env python3\n" + pack(inside)
    return pack(
        {
            "kraken-pc/kraken-pc.pyzw": (program, 0o755),
            "kraken-pc/Kraken.cmd": (WINDOWS.replace("\n", "\r\n").encode("ascii"), 0o644),
            "kraken-pc/kraken.sh": (LINUX.encode(), 0o755),
            "kraken-pc/LICENSE": ((REPO / "LICENSE").read_bytes(), 0o644),
        }
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="monta o Kraken do computador")
    parser.add_argument("--saida", type=Path, default=OUT)
    args = parser.parse_args()
    body = build()
    args.saida.parent.mkdir(parents=True, exist_ok=True)
    args.saida.write_bytes(body)
    print(f"{args.saida} ({len(body) // 1024} KB)")
    print(f"sha256 {hashlib.sha256(body).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
