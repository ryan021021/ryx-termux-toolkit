"""Os arquivos do servidor, em prateleiras (ADR-0025).

- Só existem as prateleiras desta lista. Nada aqui alcança a config, o estado, as chaves ou o resto
  do HOME, e atalho (link) não é seguido.
- Gravar é só em `arquivos` e `agentes`. As outras têm programa ou dado de programa: quem
  trocasse um arquivo ali escolheria o que roda no aparelho.
- Apagar é mandar para a lixeira, de onde dá para voltar.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from ryx.ai import agents
from ryx.core.outcome import UserError
from ryx.core.paths import Paths

TRASH = ".lixeira"
MAX_DEPTH, MAX_NAME_BYTES, MAX_LISTED = 20, 200, 1000
MAX_TEXT_BYTES = 512 * 1024
MAX_UPLOAD_BYTES = 4 * 1024**3
KEEP_FREE_BYTES = 512 * 1024**2  # o aparelho não pode ficar sem espaço por causa de um envio
CHUNK = 256 * 1024
BAD_NAME_RE = re.compile(r"[\x00-\x1f\x7f/\\]")
TRASH_ID_RE = re.compile(r"[0-9]{10}-[0-9a-f]{8}")


@dataclass(frozen=True)
class Shelf:
    id: str
    title: str
    about: str
    path: Path
    writable: bool


def shelves(paths: Paths) -> dict[str, Shelf]:
    found = (
        Shelf("arquivos", "Arquivos", "O que você quiser guardar no servidor",
              paths.data_dir / "arquivos", True),
        Shelf("agentes", "Agentes", "O que os agentes e bots podem ler",
              agents.folder(paths), True),
        Shelf("respostas", "Respostas", "O que os agentes escreveram",
              paths.data_dir / "agentes" / "respostas", False),
        Shelf("projetos", "Projetos", "Os seus programas no ar",
              paths.home / "ryx-projetos", False),
        Shelf("git", "Baixados do Git", "Os repositórios que você baixou",
              paths.home / "ryx-git", True),
        Shelf("apps", "Apps", "Os dados dos apps da loja", paths.home / "ryx-apps", False),
        Shelf("copias", "Cópias dos apps", "Baixe para guardar fora do celular",
              paths.backup_dir / "apps", False),
    )  # fmt: skip
    return {item.id: item for item in found}


def shelf(paths: Paths, name: str, writing: bool = False) -> Shelf:
    found = shelves(paths).get(name)
    if found is None:
        raise UserError("essa pasta não existe")
    if writing and not found.writable:
        raise UserError(f"{found.title} é só para ver e baixar")
    if writing:
        found.path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return found


def split(relative: str) -> list[str]:
    parts = [part for part in relative.split("/") if part]
    if len(parts) > MAX_DEPTH:
        raise UserError("pasta funda demais")
    for part in parts:
        if part in (".", "..", TRASH) or BAD_NAME_RE.search(part):
            raise UserError("nome não aceito")
        try:
            size = len(part.encode())
        except UnicodeEncodeError:
            raise UserError("nome não aceito") from None
        if size > MAX_NAME_BYTES:
            raise UserError("nome comprido demais")
    return parts


def locate(where: Shelf, relative: str, exists: bool = True) -> Path:
    """O caminho dentro da prateleira. Link em qualquer pedaço é recusado."""
    path = where.path
    for part in split(relative):
        path = path / part
        if path.is_symlink():
            raise UserError("isso é um atalho para outro lugar; não abro")
    if exists and not path.exists():
        raise UserError("não existe mais")
    return path


# ---- leitura ------------------------------------------------------------------------------------


def _entry(path: Path) -> dict[str, Any] | None:
    try:
        found = path.lstat()
    except OSError:
        return None
    kind = "atalho" if path.is_symlink() else "pasta" if path.is_dir() else "arquivo"
    size = found.st_size if kind == "arquivo" else None
    return {"name": path.name, "kind": kind, "size": size, "at": int(found.st_mtime)}


def listing(paths: Paths, name: str, relative: str) -> dict[str, Any]:
    where = shelf(paths, name)
    folder = locate(where, relative, exists=False)
    items: list[dict[str, Any]] = []
    more = False
    if folder.is_dir():
        with os.scandir(folder) as found:
            for entry in found:
                if entry.name == TRASH:
                    continue
                if len(items) >= MAX_LISTED:
                    more = True
                    break
                item = _entry(Path(entry.path))
                if item:
                    items.append(item)
    elif relative:
        raise UserError("não existe mais" if not folder.exists() else "isso é um arquivo")
    items.sort(key=lambda item: (item["kind"] != "pasta", item["name"].casefold()))
    return {
        "shelf": where.id,
        "path": "/".join(split(relative)),
        "writable": where.writable,
        "items": items,
        "more": more,
    }


def overview(paths: Paths) -> dict[str, Any]:
    return {
        "shelves": [
            {"id": s.id, "title": s.title, "about": s.about, "writable": s.writable}
            for s in shelves(paths).values()
        ],
        "trash": trash_list(paths),
        "limits": {"text": MAX_TEXT_BYTES, "upload": MAX_UPLOAD_BYTES},
    }


def _open(path: Path) -> IO[bytes]:
    """Só arquivo comum. `O_NOFOLLOW` fecha a troca por atalho entre a conferência e a abertura."""
    try:
        fd = os.open(
            path,
            os.O_RDONLY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_BINARY", 0),
        )
    except OSError as exc:
        raise UserError(f"não consegui abrir: {exc.strerror}") from exc
    if not stat.S_ISREG(os.fstat(fd).st_mode):  # antes do `fdopen`, que recusa pasta com outro erro
        os.close(fd)
        raise UserError("isso não é um arquivo comum")
    return os.fdopen(fd, "rb")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_text(paths: Paths, name: str, relative: str) -> dict[str, Any]:
    with _open(locate(shelf(paths, name), relative)) as handle:
        raw = handle.read(MAX_TEXT_BYTES + 1)
    if len(raw) > MAX_TEXT_BYTES:
        raise UserError("grande demais para abrir aqui; baixe o arquivo")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    if text is None or "\0" in text:
        raise UserError("isso não é texto; baixe o arquivo")
    return {"text": text, "base": digest(raw), "size": len(raw)}


def download(paths: Paths, name: str, relative: str) -> tuple[IO[bytes], int, str]:
    path = locate(shelf(paths, name), relative)
    handle = _open(path)
    return handle, os.fstat(handle.fileno()).st_size, path.name


# ---- escrita ------------------------------------------------------------------------------------


def _parent(where: Shelf, relative: str) -> Path:
    path = locate(where, relative, exists=False)
    if path == where.path:
        raise UserError("falta o nome")
    if not path.parent.is_dir():
        raise UserError("a pasta não existe mais")
    return path


def save_text(paths: Paths, name: str, relative: str, text: str, base: str) -> dict[str, Any]:
    """`base` é a soma do que a pessoa abriu; vazia para arquivo novo. Diferente, não grava."""
    path = _parent(shelf(paths, name, writing=True), relative)
    try:
        raw = text.encode()
    except UnicodeEncodeError:
        raise UserError("o texto tem caractere inválido") from None
    if len(raw) > MAX_TEXT_BYTES:
        raise UserError("texto grande demais")
    if path.exists():
        with _open(path) as handle:
            now = digest(handle.read(MAX_TEXT_BYTES + 1))
        if now != base:
            raise UserError("o arquivo mudou depois que você abriu; abra de novo para não perder")
    elif base:
        raise UserError("o arquivo foi apagado; salve com outro nome")
    receive(paths, name, relative, len(raw), _reader(raw), replace=True)
    return {"base": digest(raw)}


def _reader(raw: bytes) -> Callable[[int], bytes]:
    import io

    return io.BytesIO(raw).read


def receive(
    paths: Paths, name: str, relative: str, size: int, read: Callable[[int], bytes],
    replace: bool = False,
) -> dict[str, Any]:  # fmt: skip
    """Grava aos pedaços num rascunho e só põe no lugar inteiro. Nome repetido ganha um número."""
    where = shelf(paths, name, writing=True)
    path = _parent(where, relative)
    if size > MAX_UPLOAD_BYTES:
        raise UserError("arquivo grande demais; o limite é 4 GB")
    if shutil.disk_usage(where.path).free - size < KEEP_FREE_BYTES:
        raise UserError("não cabe: o aparelho ficaria sem espaço")
    draft = path.parent / f".envio-{secrets.token_hex(6)}"
    try:
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(draft, flags, 0o600), "wb") as handle:
            left = size
            while left:
                part = read(min(CHUNK, left))
                if not part:
                    raise UserError("o envio parou no meio; nada foi gravado")
                handle.write(part)
                left -= len(part)
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            os.replace(draft, path)
        else:
            path = _place(draft, path)
    except (ConnectionError, TimeoutError):
        raise  # quem mandava caiu; não é erro de gravação, e não há a quem responder
    except OSError as exc:
        raise UserError(f"não consegui gravar: {exc.strerror or type(exc).__name__}") from exc
    finally:
        draft.unlink(missing_ok=True)
    return {"name": path.name, "size": size}


def _place(draft: Path, path: Path) -> Path:
    for number in range(1, 1000):
        target = path if number == 1 else path.with_name(f"{path.stem} ({number}){path.suffix}")
        if not target.exists() and not target.is_symlink():
            os.rename(draft, target)
            return target
    raise UserError("já existe arquivo demais com esse nome")


def make_folder(paths: Paths, name: str, relative: str) -> None:
    path = _parent(shelf(paths, name, writing=True), relative)
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        raise UserError("já existe algo com esse nome") from None
    except OSError as exc:
        raise UserError(f"não consegui criar: {exc.strerror}") from exc


def move(paths: Paths, name: str, relative: str, target: str) -> None:
    where = shelf(paths, name, writing=True)
    path, new = locate(where, relative), _parent(where, target)
    if path == where.path or path in new.parents:
        raise UserError("não dá para mover para dentro dela mesma")
    if new.exists():
        raise UserError("já existe algo com esse nome")
    try:
        os.rename(path, new)
    except OSError as exc:
        raise UserError(f"não consegui mover: {exc.strerror}") from exc


# ---- lixeira ------------------------------------------------------------------------------------


def trash(paths: Paths, name: str, relative: str) -> str:
    where = shelf(paths, name, writing=True)
    path = locate(where, relative)
    if path == where.path:
        raise UserError("falta o nome")
    ident = f"{int(time.time()):010d}-{secrets.token_hex(4)}"
    box = where.path / TRASH / ident
    try:
        box.mkdir(parents=True, mode=0o700)
        note = {"path": "/".join(split(relative)), "at": int(time.time())}
        (box / "de.json").write_text(json.dumps(note), encoding="utf-8")
        os.rename(path, box / "item")
    except OSError as exc:
        raise UserError(f"não consegui apagar: {exc.strerror}") from exc
    return ident


def _box(where: Shelf, ident: str) -> tuple[Path, str]:
    if not TRASH_ID_RE.fullmatch(ident):
        raise UserError("isso não está na lixeira")
    box = where.path / TRASH / ident
    try:
        origin = json.loads((box / "de.json").read_text(encoding="utf-8"))["path"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise UserError("isso não está na lixeira") from None
    if not isinstance(origin, str) or not (box / "item").exists():
        raise UserError("isso não está na lixeira")
    return box, origin


def trash_list(paths: Paths) -> list[dict[str, Any]]:
    found = []
    for where in shelves(paths).values():
        folder = where.path / TRASH
        if not where.writable or not folder.is_dir():
            continue
        for box in folder.iterdir():
            with contextlib.suppress(UserError):
                _path, origin = _box(where, box.name)
                item = {"shelf": where.id, "id": box.name, "path": origin}
                found.append({**item, "at": int(box.name[:10])})
    return sorted(found, key=lambda item: -item["at"])[:MAX_LISTED]


def restore(paths: Paths, name: str, ident: str) -> str:
    """Volta para onde estava; se o lugar foi ocupado, ganha um número."""
    where = shelf(paths, name, writing=True)
    box, origin = _box(where, ident)
    path = locate(where, origin, exists=False)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        placed = _place(box / "item", path)
        shutil.rmtree(box)
    except OSError as exc:
        raise UserError(f"não consegui voltar: {exc.strerror}") from exc
    return placed.relative_to(where.path).as_posix()


def empty_trash(paths: Paths, apply: bool) -> tuple[int, int]:
    """(itens, bytes) que estão lá. Com `apply`, apaga de vez."""
    count = size = 0
    for where in shelves(paths).values():
        folder = where.path / TRASH
        if not where.writable or folder.is_symlink() or not folder.is_dir():
            continue
        for box in folder.iterdir():
            if TRASH_ID_RE.fullmatch(box.name) and not box.is_symlink():
                count, size = count + 1, size + folder_size(box)
                if apply:
                    shutil.rmtree(box, ignore_errors=True)
    return count, size


def folder_size(path: Path, limit: int = 200_000) -> int:
    """Soma sem seguir link. Para em `limit` arquivos: pasta enorme não prende o painel."""
    total, seen = 0, 0
    for folder, _dirs, names in os.walk(path):
        for name in names:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(folder, name)).st_size
            seen += 1
            if seen >= limit:
                return total
    return total
