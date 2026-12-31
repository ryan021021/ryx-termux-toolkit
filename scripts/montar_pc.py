"""Monta o Kraken do computador: `dist/kraken-pc.zip` e, no Windows, `dist/Instalar-Kraken.exe`.

    python scripts/montar_pc.py [--saida ARQ]

Dentro vão `kraken-pc.pyzw` (o programa, em Python puro), `Kraken.cmd` para o Windows e `kraken.sh`
para o Linux. O computador precisa ter Python 3.11 ou mais novo, com tkinter, e o cliente `ssh`.
Os arquivos saem do último commit, com data fixa: o mesmo commit dá sempre o mesmo zip.

O instalador é `apps/pc/Kraken.cs` com o programa dentro, compilado pelo csc.exe do
Windows.
Ele não tem assinatura digital. O compilador grava a hora: dois iguais por dentro têm somas
diferentes.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "dist" / "kraken-pc.zip"
SETUP = "Instalar-Kraken.exe"
MARK = "src/ryx/static/icone-192.png"
VERSION_RE = re.compile(r'^version = "(\d+\.\d+\.\d+)"$', re.M)
WHEN = (2026, 1, 1, 0, 0, 0)
START = '''"""Entrada do Kraken no computador."""

import sys

if sys.version_info < (3, 11):
    raise SystemExit("o Kraken precisa do Python 3.11 ou mais novo")

from ryx.cli import main
from ryx.desktop.remote_window import launch

sys.exit(launch(main, sys.argv[1:]))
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


def sources(commit: str, *paths: str) -> dict[str, bytes]:
    """Os arquivos de `src/ryx`, ou de `paths`, no commit, sem o que estiver solto na pasta."""
    done = subprocess.run(  # noqa: S603
        ["git", "archive", "--format=tar", commit, *(paths or ("src/ryx",))],  # noqa: S607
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


def program(commit: str = "HEAD") -> bytes:
    """O programa num arquivo só, que o Python abre direto."""
    inside = {name: (body, 0o644) for name, body in sources(commit).items()}
    inside["__main__.py"] = START.encode(), 0o644
    return b"#!/usr/bin/env python3\n" + pack(inside)


def build(commit: str = "HEAD") -> bytes:
    return pack(
        {
            "kraken-pc/kraken-pc.pyzw": (program(commit), 0o755),
            "kraken-pc/Kraken.cmd": (WINDOWS.replace("\n", "\r\n").encode("ascii"), 0o644),
            "kraken-pc/kraken.sh": (LINUX.encode(), 0o755),
            "kraken-pc/LICENSE": ((REPO / "LICENSE").read_bytes(), 0o644),
        }
    )


def compiler() -> Path | None:
    """O csc.exe do .NET Framework, que vem com o Windows. None fora dele."""
    root = Path(os.environ.get("SystemRoot", "")) / "Microsoft.NET"
    found = [root / f / "v4.0.30319" / "csc.exe" for f in ("Framework64", "Framework")]
    return next((path for path in found if sys.platform == "win32" and path.is_file()), None)


def setup(csc: Path, commit: str = "HEAD") -> bytes:
    """O instalador do Windows, com o programa, o ícone e a licença dentro."""
    parts = sources(commit, "apps/pc", "LICENSE", "pyproject.toml", MARK)
    version = VERSION_RE.search(parts["pyproject.toml"].decode())
    if version is None:
        raise SystemExit("erro: não achei a versão no pyproject.toml")
    about = (
        "using System.Reflection;\n"
        '[assembly: AssemblyTitle("Kraken Mesh")]\n[assembly: AssemblyProduct("Kraken Mesh")]\n'
        f'[assembly: AssemblyVersion("{version[1]}.0")]\n'
        f'[assembly: AssemblyInformationalVersion("{version[1]}")]\n'
    )
    files = {
        "Kraken.cs": parts["apps/pc/Kraken.cs"],
        "About.cs": about.encode(),
        "kraken.ico": parts["apps/pc/kraken.ico"],
        "kraken.manifest": parts["apps/pc/kraken.manifest"],
        "license": parts["LICENSE"],
        "mark": parts[MARK.removeprefix("src/")],
        "program": program(commit),
    }
    with tempfile.TemporaryDirectory() as raw:
        folder = Path(raw)
        for name, body in files.items():
            (folder / name).write_bytes(body)
        done = subprocess.run(  # noqa: S603
            [str(csc), "/nologo", "/target:winexe", "/platform:anycpu", "/optimize+",
             "/warnaserror+", "/codepage:65001", "/utf8output", f"/out:{SETUP}",
             "/win32icon:kraken.ico",
             "/win32manifest:kraken.manifest", "/resource:mark,mark",
             "/resource:license,license", "/resource:program,program", "/r:System.dll",
             "/r:System.Core.dll", "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
             "Kraken.cs", "About.cs"],
            cwd=folder, capture_output=True, timeout=120, check=False,
        )  # fmt: skip
        if done.returncode:
            raise SystemExit(f"erro: csc: {done.stdout.decode(errors='replace')[:1500]}")
        return (folder / SETUP).read_bytes()


def main() -> int:
    parser = argparse.ArgumentParser(description="monta o Kraken do computador")
    parser.add_argument("--saida", type=Path, default=OUT)
    args = parser.parse_args()
    args.saida.parent.mkdir(parents=True, exist_ok=True)
    made = {args.saida: build()}
    csc = compiler()
    if csc:
        made[args.saida.with_name(SETUP)] = setup(csc)
    for path, body in made.items():
        path.write_bytes(body)
        print(f"{path} ({len(body) // 1024} KB)")
        print(f"sha256 {hashlib.sha256(body).hexdigest()}")
    if not csc:
        print("instalador do Windows: não montado, porque o compilador dele só existe no Windows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
