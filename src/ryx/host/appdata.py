"""Cópia dos dados de um app da loja, e a volta dela (ADR-0030).

- A cópia é um `.tar.gz` com o SHA-256 ao lado, em `backups/apps/APP`, só para o dono.
- Pasta vazia entra: banco de dados não abre sem as dele. Atalho e soquete ficam de fora.
- Voltar monta tudo ao lado, confere e só então troca. O que estava no lugar vira cópia antes.
- Quem chama para o app: copiar um banco aberto daria uma cópia que não abre.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.host import files

KEEP = 5  # por app
BEFORE = ".antes"  # onde ficam os dados de agora, durante a troca
NAME_RE = re.compile(r"\d{8}-\d{6}(-\d+)?\.tar\.gz")
MAX_MEMBERS = 200_000
ROOM_BYTES = 500 * 1024 * 1024  # celular sem espaço para tudo: sempre sobra isto
CHUNK = 1024 * 1024


def shelf(paths: Paths, app_id: str) -> Path:
    return paths.backup_dir / "apps" / app_id


def data(paths: Paths, app_id: str) -> Path:
    return paths.home / "ryx-apps" / app_id


def copies(paths: Paths, app_id: str) -> list[Path]:
    """Da mais nova para a mais velha."""
    try:
        found = [p for p in shelf(paths, app_id).iterdir() if NAME_RE.fullmatch(p.name)]
    except OSError:
        return []
    return sorted((p for p in found if p.is_file()), key=_order, reverse=True)


def _next(paths: Paths, app_id: str) -> str:
    """Nome sempre depois da mais nova: relógio que volta não faz a limpeza apagar a de agora."""
    last, count = max((_order(p) for p in copies(paths, app_id)), default=("", 0))
    stamp = time.strftime("%Y%m%d%H%M%S")
    if stamp > last:
        return f"{stamp[:8]}-{stamp[8:]}.tar.gz"
    return f"{last[:8]}-{last[8:]}-{count + 1}.tar.gz"


def _order(path: Path) -> tuple[str, int]:
    stamp, _, count = path.name.removesuffix(".tar.gz").replace("-", "", 1).partition("-")
    return stamp, int(count or 1)


def overview(paths: Paths, app_id: str) -> dict[str, Any]:
    folder = data(paths, app_id)
    return {
        "bytes": files.folder_size(folder) if folder.is_dir() else None,
        "copies": [
            {"name": item.name, "at": int(item.stat().st_mtime), "bytes": item.stat().st_size}
            for item in copies(paths, app_id)
        ],
    }


def room(folder: Path, need: int) -> None:
    while not folder.exists():
        folder = folder.parent
    free = shutil.disk_usage(folder).free
    if free - need < ROOM_BYTES:
        raise UserError(
            f"falta espaço: isto usa até {_mb(need)} MB e o celular tem {_mb(free)} MB livres; "
            f"deixo sempre {_mb(ROOM_BYTES)} MB de sobra"
        )


def _mb(size: int) -> int:
    return max(1, round(size / 1024**2))


def _digest(path: Path) -> str:
    found = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            found.update(chunk)
    return found.hexdigest()


def _seal(path: Path) -> Path:
    return path.with_name(path.name + ".sha256")


def save(paths: Paths, app_id: str, spare: str = "") -> tuple[Path, int]:
    """Copia e devolve (arquivo, itens que ficaram de fora). `spare` não sai na limpeza."""
    folder, place = data(paths, app_id), shelf(paths, app_id)
    if folder.is_symlink() or not folder.is_dir():
        raise UserError(f"{app_id} ainda não gravou nada neste aparelho")
    room(paths.backup_dir, files.folder_size(folder))
    place.mkdir(parents=True, exist_ok=True, mode=0o700)
    skipped = 0

    def only_plain(member: tarfile.TarInfo) -> tarfile.TarInfo | None:
        nonlocal skipped
        if member.isfile() or member.isdir():
            return member
        skipped += 1
        return None

    fd, name = tempfile.mkstemp(dir=place, prefix=".copia-")
    draft = Path(name)
    try:
        with os.fdopen(fd, "wb") as raw:
            # Sem `dereference`, dois nomes do mesmo arquivo virariam um atalho dentro do tar.
            with tarfile.open(fileobj=raw, mode="w:gz", compresslevel=3) as tar:
                tar.inodes = _Never()
                tar.add(folder, arcname=app_id, filter=only_plain)
            raw.flush()
            os.fsync(raw.fileno())
        final = place / _next(paths, app_id)
        _seal(final).write_text(f"{_digest(draft)}\n", encoding="ascii")
        os.replace(draft, final)
    except (OSError, tarfile.TarError) as exc:
        draft.unlink(missing_ok=True)
        raise UserError(f"não consegui copiar os dados: {exc}") from exc
    for old in copies(paths, app_id)[KEEP:]:
        if old.name != spare:
            old.unlink(missing_ok=True)
            _seal(old).unlink(missing_ok=True)
    return final, skipped


class _Never(dict):  # type: ignore[type-arg]
    """O tarfile lembra os arquivos já vistos para gravar atalho; aqui ele nunca lembra."""

    def __setitem__(self, _key: Any, _value: Any) -> None:
        return


def check(paths: Paths, app_id: str, name: str) -> Path:
    """A cópia pedida, inteira. O nome vem de fora: só vale o formato daqui."""
    if not NAME_RE.fullmatch(name):
        raise UserError("nome de cópia inválido; veja as que existem com: ryx store copies APP")
    path = shelf(paths, app_id) / name
    if path.is_symlink() or not path.is_file():
        raise UserError(f"não achei a cópia {name} de {app_id}")
    try:
        wanted = _seal(path).read_text(encoding="ascii").strip()
    except (OSError, ValueError) as exc:
        raise UserError(f"a cópia {name} perdeu a soma de verificação; não uso") from exc
    if _digest(path) != wanted:
        raise UserError(f"a cópia {name} está estragada: a soma não bate; não uso")
    return path


def _member(member: tarfile.TarInfo, target: str) -> tarfile.TarInfo | None:
    if not (member.isfile() or member.isdir()):
        raise UserError("a cópia tem algo que não é arquivo nem pasta; não uso")
    safe = tarfile.data_filter(member, target)
    # Banco de dados recusa pasta que outros possam ler.
    return safe.replace(mode=0o700, deep=False) if safe.isdir() else safe


def unpack(paths: Paths, app_id: str, path: Path) -> Path:
    """Abre a cópia numa pasta ao lado da de verdade e devolve essa pasta."""
    parent = data(paths, app_id).parent
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with tarfile.open(path, mode="r:gz") as tar:
            need = 0
            for count, member in enumerate(tar):
                need += member.size
                if count >= MAX_MEMBERS:
                    raise UserError("a cópia tem arquivos demais; não uso")
            room(parent, need)
            box = Path(tempfile.mkdtemp(prefix=".voltando-", dir=parent))
            try:
                tar.extractall(box, filter=_member)  # noqa: S202 — cada item passa no filtro
                if [item.name for item in box.iterdir()] != [app_id]:
                    raise UserError(f"esta cópia não é de {app_id}")
            except BaseException:
                shutil.rmtree(box, ignore_errors=True)
                raise
    except (OSError, EOFError, ValueError, tarfile.TarError) as exc:
        raise UserError(f"não consegui abrir a cópia: {exc}") from exc
    return box


def swap(paths: Paths, app_id: str, box: Path) -> None:
    """Troca os dados pelos de `box`. Se a troca falhar, os de antes voltam ao lugar."""
    place = data(paths, app_id)
    old = box / BEFORE
    try:
        if place.exists():
            os.rename(place, old)
        try:
            os.rename(box / app_id, place)
        except OSError:
            if old.exists():
                os.rename(old, place)
            raise
    except OSError as exc:
        raise UserError(f"não consegui trocar os dados: {exc.strerror}") from exc
    finally:
        if place.exists():
            shutil.rmtree(box, ignore_errors=True)
