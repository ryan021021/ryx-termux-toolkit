#!/usr/bin/env python3
"""Gera o pacote de código do ryx de forma reproduzível, com SHA256SUMS, e confere um pacote.

Uso: python scripts/build-release.py [--ref HEAD] [--out dist]
     python scripts/build-release.py --check PASTA
O pacote sai do commit, não da pasta: mudança sem commit fica de fora (e gera aviso). O mesmo
commit dá o mesmo SHA-256 com a mesma zlib; entre zlibs diferentes, compare o SHA-256 do tar sem
compressão, que o script também mostra. As somas provam integridade, não autoria: não há
assinatura.
Saída 0 ok; 1 falha ou pacote que não confere; 2 uso errado. Não cria tag nem publica nada.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SUMS = "SHA256SUMS"
SUM_LINE = re.compile(r"(?P<digest>[0-9a-f]{64}) [ *](?P<name>[A-Za-z0-9][A-Za-z0-9._+-]*)")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+[A-Za-z0-9.+-]*")
INIT_VERSION = re.compile(r'^__version__ = "([^"]+)"$', re.M)


class ReleaseError(Exception):
    """Erro com mensagem para o usuário."""


def git(repo: Path, *args: str) -> bytes:
    try:
        done = subprocess.run(  # noqa: S603
            ["git", "-C", str(repo), *args],  # noqa: S607
            capture_output=True,
            check=False,
            timeout=120,
        )
    except FileNotFoundError as exc:
        raise ReleaseError("git não encontrado") from exc
    except subprocess.TimeoutExpired as exc:
        raise ReleaseError(f"git {args[0]} passou de 120 s") from exc
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", "replace").strip()
        raise ReleaseError(f"git {args[0]} falhou: {detail}")
    return done.stdout


def read_version(repo: Path, commit: str) -> str:
    """Versão do commit; pyproject.toml e __init__.py precisam concordar."""
    project = tomllib.loads(git(repo, "show", f"{commit}:pyproject.toml").decode("utf-8"))
    version = project["project"]["version"]
    if not VERSION.fullmatch(version):
        raise ReleaseError(f"versão estranha no pyproject.toml: {version!r}")
    init = INIT_VERSION.search(git(repo, "show", f"{commit}:src/ryx/__init__.py").decode("utf-8"))
    if init is None or init[1] != version:
        found = init[1] if init else "nenhuma"
        raise ReleaseError(f"versões diferentes: pyproject.toml {version}, __init__.py {found}")
    return version


def build_tar(repo: Path, commit: str, prefix: str) -> bytes:
    """Tar com ordem, dono, modo e data fixos, a partir do que o git guarda no commit."""
    stamp = int(git(repo, "show", "-s", "--format=%ct", commit))
    source = io.BytesIO(git(repo, "archive", "--format=tar", commit))
    result = io.BytesIO()
    # O comentário com o commit é o mesmo do git archive: `git get-tar-commit-id` lê.
    with (
        tarfile.open(fileobj=source, mode="r:") as original,
        tarfile.open(
            fileobj=result, mode="w", format=tarfile.PAX_FORMAT, pax_headers={"comment": commit}
        ) as package,
    ):
        for member in sorted(original.getmembers(), key=lambda item: item.name):
            if member.isdir():
                continue
            if not member.isreg():
                raise ReleaseError(f"o pacote só aceita arquivo comum: {member.name}")
            clean = tarfile.TarInfo(f"{prefix}/{member.name}")
            clean.size = member.size
            clean.mtime = stamp
            clean.mode = 0o755 if member.mode & 0o100 else 0o644
            package.addfile(clean, original.extractfile(member))
    return result.getvalue()


def pack(raw: bytes) -> bytes:
    """Gzip sem nome nem data. O gzip.compress muda o cabeçalho conforme a versão do Python."""
    result = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", compresslevel=9, fileobj=result, mtime=0) as handle:
        handle.write(raw)
    return result.getvalue()


def write_atomic(path: Path, content: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def build(repo: Path, ref: str, out: Path) -> Path:
    commit = git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    commit_id = commit.decode("ascii").strip()
    version = read_version(repo, commit_id)
    name = f"ryx-termux-toolkit-{version}"
    raw = build_tar(repo, commit_id, name)
    packed = pack(raw)
    out.mkdir(parents=True, exist_ok=True)
    package = out / f"{name}.tar.gz"
    digest = hashlib.sha256(packed).hexdigest()
    write_atomic(package, packed)
    write_atomic(out / SUMS, f"{digest}  {package.name}\n".encode("ascii"))
    print(f"commit:  {commit_id}")
    print(f"pacote:  {package}")
    print(f"sha256:  {digest}")
    print(f"tar sem compressão, sha256:  {hashlib.sha256(raw).hexdigest()}")
    if git(repo, "status", "--porcelain"):
        print("aviso: há mudança sem commit na pasta; ela não entrou no pacote", file=sys.stderr)
    if f"v{version}" not in git(repo, "tag", "--points-at", commit_id).decode("utf-8").split():
        print(f"aviso: o commit não tem a tag v{version}; não é um lançamento", file=sys.stderr)
    return package


def check(folder: Path) -> int:
    """Confere cada linha do SHA256SUMS; linha malformada, arquivo ausente ou trocado reprova."""
    lines = (folder / SUMS).read_text(encoding="utf-8").splitlines()
    if not lines:
        raise ReleaseError(f"{SUMS} está vazio")
    status = 0
    for line in lines:
        match = SUM_LINE.fullmatch(line)
        if match is None:
            raise ReleaseError(f"linha malformada no {SUMS}: {line!r}")
        name = match["name"]
        path = folder / name
        if not path.is_file():
            print(f"{name}: FALTANDO")
            status = 1
            continue
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if digest == match["digest"]:
            print(f"{name}: OK")
        else:
            print(f"{name}: NÃO CONFERE (não instale)")
            status = 1
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ref", default="HEAD", help="commit, branch ou tag (padrão: HEAD)")
    parser.add_argument("--out", default=REPO / "dist", type=Path, help="pasta de saída")
    parser.add_argument("--repo", default=REPO, type=Path, help="repositório git de origem")
    parser.add_argument("--check", metavar="PASTA", type=Path, help="só confere o SHA256SUMS dali")
    args = parser.parse_args(argv)
    try:
        if args.check is not None:
            return check(args.check)
        build(args.repo, args.ref, args.out)
    except ReleaseError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
    except (OSError, UnicodeDecodeError) as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
