"""Repositórios baixados do Git, para usar aqui ou pôr no ar (ADR-0028).

- Baixar só copia arquivos para `~/ryx-git`: nada do repositório é instalado nem executado, e os
  ganchos do git ficam desligados.
- Pôr no ar é outro passo, com plano e confirmação, e usa a publicação do `projects`.
- A busca manda o texto digitado ao GitHub, sem conta, e só quando a pessoa pede.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import shutil
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ryx.core.locks import LockBusy, exclusive
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.text import printable
from ryx.host import files, projects, web

SHELF = "git"
NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,63}")
FULL_RE = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
URL_RE = re.compile(r"\s*url\s*=\s*(\S+)\s*")
SEARCH = "https://api.github.com/search/repositories"
FOUND = 20
MIN_FREE = 1024**3
PULL_S = 600
# Só https, e nenhum gancho: nem os que a pessoa pôs para todos os repositórios dela.
GIT = ("git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
       "-c", "core.hooksPath=/dev/null")  # fmt: skip


def root(paths: Paths) -> Path:
    return files.shelves(paths)[SHELF].path


def tidy(text: str) -> str:
    """O endereço do repositório. Página de dentro do GitHub vira o repositório dela."""
    text = text.strip()
    parts = urllib.parse.urlsplit(text)
    if parts.scheme == "https" and parts.netloc in ("github.com", "www.github.com"):
        full = "/".join(parts.path.strip("/").split("/")[:2]).removesuffix(".git")
        if not FULL_RE.fullmatch(full):
            raise UserError("esse endereço do GitHub não é de um repositório")
        return f"https://github.com/{full}"
    kind, where = projects.check_source(text) if "://" in text else ("", "")
    if kind != "git":
        raise UserError("cole o endereço do repositório, começando com https://")
    return where


def name_of(url: str) -> str:
    last = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rstrip("/").rpartition("/")[2])
    name = re.sub(r"[^A-Za-z0-9._-]", "-", last.removesuffix(".git")).lstrip(".-")[:64]
    if not NAME_RE.fullmatch(name):
        raise UserError("não achei o nome do repositório nesse endereço")
    return name


def find(paths: Paths, name: str) -> Path:
    folder = root(paths) / name
    if not NAME_RE.fullmatch(name) or folder.is_symlink() or not (folder / ".git").is_dir():
        raise UserError(f"não está baixado: {printable(name, 64)}")
    return folder


def names(paths: Paths) -> list[str]:
    try:
        inside = sorted(root(paths).iterdir(), key=lambda path: path.name.lower())
    except OSError:
        return []
    found = []
    for path in inside:
        with contextlib.suppress(UserError):
            found.append(find(paths, path.name).name)
    return found


# ---- busca --------------------------------------------------------------------------------------


def search(text: str, read: Callable[[str], str] = web.fetch) -> list[dict[str, Any]]:
    """Repositórios públicos do GitHub, dos mais usados para os menos."""
    text = " ".join(text.split())
    if not 2 <= len(text) <= 80 or text != printable(text, 80):
        raise UserError("busque com 2 a 80 letras")
    query = urllib.parse.urlencode({"q": text, "sort": "stars", "per_page": FOUND})
    try:
        items = json.loads(read(f"{SEARCH}?{query}"))["items"]
        rows = [_row(item) for item in items[:FOUND]]
    except UserError as exc:
        if re.search(r"HTTP (403|429)", str(exc)):
            raise UserError("o GitHub aceita poucas buscas por minuto; espere um pouco") from None
        raise UserError(f"o GitHub não respondeu à busca: {exc}") from None
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise UserError("o GitHub respondeu de um jeito que não entendi") from None
    return [row for row in rows if row is not None]


def _row(item: dict[str, Any]) -> dict[str, Any] | None:
    """O endereço sai do nome conferido, e não do que a resposta traz como link."""
    full = item["full_name"]
    if not isinstance(full, str) or not FULL_RE.fullmatch(full):
        return None
    stars, size = item.get("stargazers_count"), item.get("size")
    terms = item.get("license") or {}
    return {
        "name": full,
        "url": f"https://github.com/{full}",
        "about": printable(item.get("description") or "", 240),
        "stars": stars if type(stars) is int else None,
        "mb": max(1, size // 1024) if type(size) is int else None,
        "language": printable(item["language"], 40) if item.get("language") else None,
        "license": printable(terms["spdx_id"], 40) if terms.get("spdx_id") else None,
        "day": printable(item.get("pushed_at") or "", 10).rstrip("…") or None,
        "archived": item.get("archived") is True,
    }


# ---- baixar, atualizar e apagar -----------------------------------------------------------------


def planned(paths: Paths, text: str) -> tuple[str, str]:
    """(endereço, nome) do que seria baixado, já conferido."""
    url = tidy(text)
    name = name_of(url)
    if (root(paths) / name).exists():
        raise UserError(
            f"{name} já está baixado; para buscar o que mudou: ryx projects pull {name}"
        )
    if shutil.which("git") is None:
        raise UserError("falta o git; instale com: pkg install git")
    return url, name


@contextlib.contextmanager
def _alone(paths: Paths):
    paths.state_dir.mkdir(parents=True, exist_ok=True)
    try:
        with exclusive(paths.state_dir / "git.lock", 1.0):
            yield
    except LockBusy as exc:
        raise UserError("já há um repositório sendo baixado; espere terminar") from exc


def get(paths: Paths, text: str, run: projects.Runner = projects.run_command) -> str:
    """Baixa ao lado e só troca o nome no fim: download cortado não vira repositório."""
    with _alone(paths):
        url, name = planned(paths, text)
        base = root(paths)
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        for left in base.glob(".baixando-*"):  # sobra de um download que caiu
            shutil.rmtree(left, ignore_errors=True)
        if shutil.disk_usage(base).free < MIN_FREE:
            raise UserError("menos de 1 GB livre: libere espaço antes de baixar")
        draft = base / f".baixando-{secrets.token_hex(4)}"
        command = [*GIT, "clone", "--depth", "1", "--no-tags", "--", url, str(draft)]
        try:
            projects.must(run, command, base, projects.CLONE_S, "baixar o repositório")
            draft.rename(base / name)
        finally:
            shutil.rmtree(draft, ignore_errors=True)
    return name


def pull(paths: Paths, name: str, run: projects.Runner = projects.run_command) -> bool:
    """Busca o que mudou. Mudança feita aqui nunca é apagada: o git recusa. True se mudou."""
    folder = find(paths, name)
    with _alone(paths):
        before = _head(folder)
        command = [*GIT, "pull", "--ff-only", "--no-rebase", "--no-tags"]
        projects.must(run, command, folder, PULL_S, "atualizar o repositório")
        return _head(folder) != before


def _head(folder: Path) -> str | None:
    try:
        text = (folder / ".git" / "HEAD").read_text(encoding="utf-8").strip()
        if not text.startswith("ref: refs/"):
            return text
        name = text.removeprefix("ref: ")
        loose = folder / ".git" / name
        if loose.is_file():
            return loose.read_text(encoding="utf-8").strip()
        packed = (folder / ".git" / "packed-refs").read_text(encoding="utf-8")
        return next(line.split()[0] for line in packed.splitlines() if line.endswith(f" {name}"))
    except (OSError, ValueError, StopIteration, IndexError):
        return None


def drop(paths: Paths, name: str) -> str:
    find(paths, name)
    return files.trash(paths, SHELF, name)


# ---- estado -------------------------------------------------------------------------------------


def _origin(folder: Path) -> str | None:
    """De onde veio, sem a senha que alguém possa ter posto no endereço à mão."""
    try:
        lines = (folder / ".git" / "config").read_text(encoding="utf-8")[:65_536].splitlines()
        url = next(match[1] for line in lines if (match := URL_RE.fullmatch(line)))
        parts = urllib.parse.urlsplit(url)
        bare = parts._replace(netloc=parts.netloc.rpartition("@")[2], query="", fragment="")
        return printable(urllib.parse.urlunsplit(bare), 300)
    except (OSError, ValueError, StopIteration):
        return None


def project_name(name: str) -> str:
    """O nome no ar: o do repositório, no formato que o serviço aceita."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    slug = (slug if slug[:1].isalpha() else f"p-{slug}")[:24].strip("-")
    if not projects.NAME_RE.fullmatch(slug):
        raise UserError("esse nome não serve para um projeto; use: ryx projects deploy")
    return slug


def overview(paths: Paths) -> list[dict[str, Any]]:
    live = {item["source"]: key for key, item in projects.load(paths).items()}
    found = []
    for name in names(paths):
        folder = root(paths) / name
        try:
            kind = projects.detect(folder).name
        except (UserError, OSError):
            kind = None
        mark = folder / ".git" / "FETCH_HEAD"
        try:
            at = int((mark if mark.exists() else folder / ".git" / "HEAD").stat().st_mtime)
        except OSError:
            at = None
        found.append(
            {
                "name": name,
                "source": _origin(folder),
                "kind": kind,  # None: não é algo que o ryx saiba pôr no ar
                "at": at,
                "project": live.get(str(folder.resolve())),
            }
        )
    return found
