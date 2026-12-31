"""Backup em .tar.gz com manifesto e SHA-256. A restauração só escreve dentro do destino pedido."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import tarfile
import tempfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import IO

from ryx.core.paths import Paths
from ryx.core.permissions import inside, safe_relative
from ryx.core.state import flush_folder, flush_to_disk
from ryx.core.text import printable
from ryx.network.mesh import mesh_files

MANIFEST = "manifest.json"
MANIFEST_VERSION = 1
MEMBER_RE = re.compile(r"^files/\d+$")
NAME_RE = re.compile(r"^ryx-(\d{8}-\d{6})(?:-(\d+))?\.tar\.gz$")
CHUNK = 1024 * 1024
# Tetos contra backup hostil: sem eles, um .tar.gz pequeno pede memória sem limite ao ser lido.
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_FILES = 50_000
MAX_RUN_BYTES = 32 * 1024 * 1024  # cabem o manifesto e 50 mil cabeçalhos de 512 bytes seguidos
MAX_SIDECAR_BYTES = 4096
MAX_MESSAGE = 8000
LEFT_OUT = (
    "ficam fora: contas de IA, bots e variáveis de projeto (têm senha), e os seus arquivos e o "
    "código dos projetos (use --path)"
)
READ_ERRORS = (tarfile.TarError, EOFError, zlib.error, gzip.BadGzipFile)
# Com dir_fd dá para gravar sem seguir link que apareça no meio do caminho. O Windows não tem.
FOLLOWS_NO_LINK = (
    hasattr(os, "O_NOFOLLOW")
    and {
        os.open,
        os.mkdir,
        os.rename,
        os.unlink,
    }
    <= os.supports_dir_fd
)
PRIVATE_FILE = 0o600
PRIVATE_DIR = 0o700


class BackupError(RuntimeError):
    """Backup impossível, corrompido ou inseguro; a mensagem diz o motivo.

    O motivo pode citar nome vindo do próprio backup, então sai limpo para o terminal.
    """

    def __init__(self, message: str) -> None:
        super().__init__(printable(message, MAX_MESSAGE))


@dataclass(frozen=True)
class BackupResult:
    archive: Path
    files: int
    skipped: list[str] = field(default_factory=list)


class _HashingReader:
    """Repassa a leitura e calcula o SHA-256 do que de fato foi lido (uma leitura só)."""

    def __init__(self, handle) -> None:
        self._handle = handle
        self.digest = hashlib.sha256()

    def read(self, size: int = -1) -> bytes:
        chunk = self._handle.read(size)
        self.digest.update(chunk)
        return chunk


class _BoundedGzip(gzip.GzipFile):
    """Limita o que se lê sem pular: é assim, seguido, que o tarfile lê cabeçalho estendido.

    Conteúdo de arquivo não conta, porque o tarfile reposiciona antes de cada pedaço. Conta a soma,
    e não cada leitura, porque versões novas do Python leem o cabeçalho em pedaços de 1 MiB.
    """

    _run = 0

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._run = 0
        return super().seek(offset, whence)

    def read(self, size: int | None = -1) -> bytes:
        if size is None or size < 0 or self._run + size > MAX_RUN_BYTES:
            raise BackupError("cabeçalho do backup grande demais")
        self._run += size
        return super().read(size)


@contextmanager
def _open_archive(raw: IO[bytes]) -> Iterator[tarfile.TarFile]:
    with (
        _BoundedGzip(fileobj=raw, mode="rb") as unzipped,
        tarfile.open(fileobj=unzipped, mode="r:") as tar,
    ):
        for count, _member in enumerate(tar):
            if count > MAX_FILES:  # o manifesto é o item a mais
                raise BackupError(f"backup com mais de {MAX_FILES} arquivos")
        yield tar


def _sha256(handle: IO[bytes]) -> str:
    digest = hashlib.sha256()
    for chunk in iter(lambda: handle.read(CHUNK), b""):
        digest.update(chunk)
    return digest.hexdigest()


def _sha256_file(path: Path) -> str:
    with path.open("rb") as handle:
        return _sha256(handle)


def _sidecar(archive: Path) -> Path:
    """O `.sha256` que acompanha o backup."""
    return archive.with_name(archive.name + ".sha256")


def _logical_name(path: Path, home: Path) -> str:
    """Caminho relativo e portátil para guardar no manifesto.

    Nunca absoluto, nunca `..`, nunca `:` nem barra invertida: a restauração recusaria.
    """
    resolved = path.resolve()
    try:
        prefix, parts = "home", resolved.relative_to(home.resolve()).parts
    except ValueError:
        prefix, parts = "abs", tuple(p for p in resolved.parts if p not in (resolved.anchor, ""))
    return str(PurePosixPath(prefix, *[re.sub(r"[:\\]", "_", p) for p in parts]))


def _collect(sources: list[Path], node_key: Path, env_dir: Path) -> tuple[list[Path], list[str]]:
    """Arquivos a salvar, sem repetir o mesmo arquivo (mesmo caminho resolvido) e sem links.

    A chave privada do nó só entra se for pedida pelo nome, nunca de carona numa pasta.
    """
    files: list[Path] = []
    skipped: list[str] = []
    seen: set[Path] = set()

    def add(path: Path) -> None:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            files.append(path)

    for source in sources:
        if source.is_symlink():
            skipped.append(f"{source}: link simbólico")
        elif source.is_file():
            add(source)
        elif source.is_dir():
            for item in [source, *sorted(source.rglob("*"))]:
                if item.is_symlink():
                    skipped.append(f"{item}: link simbólico")
                elif item.resolve() == node_key:
                    skipped.append(f"{item}: chave privada do nó (só entra pedida pelo nome)")
                elif item.is_file() and item.resolve().parent == env_dir != source.resolve():
                    skipped.append(f"{item}: variáveis de projeto (só entram com --path na pasta)")
                elif item.is_file():
                    add(item)
                elif not item.is_dir():
                    skipped.append(f"{item}: não é arquivo comum")
                elif not os.access(item, os.R_OK | os.X_OK):  # o rglob pula calado
                    skipped.append(f"{item}: sem permissão de leitura; o que há dentro ficou fora")
        else:
            skipped.append(f"{source}: não existe")
    return files, skipped


def _reserve_archive(directory: Path, stamp: str) -> Path:
    """Cria (O_EXCL) um arquivo vazio com nome livre; dois processos nunca ganham o mesmo nome."""
    counter = 1
    while True:
        suffix = "" if counter == 1 else f"-{counter}"
        candidate = directory / f"ryx-{stamp}{suffix}.tar.gz"
        try:
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, PRIVATE_FILE)
        except FileExistsError:
            counter += 1
            continue
        os.close(fd)
        return candidate


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR)
    if os.name == "posix":
        os.chmod(path, PRIVATE_DIR)


def _write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, PRIVATE_FILE)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.chmod(path, PRIVATE_FILE)


def _add_file(tar: tarfile.TarFile, file: Path, member: str, home: Path) -> dict:
    """Grava o arquivo no tar lendo uma vez só; o hash do manifesto é o do que foi gravado."""
    mode = file.stat().st_mode & 0o777
    with file.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(0)
        info = tarfile.TarInfo(member)
        info.size = size
        info.mode = mode
        reader = _HashingReader(handle)
        tar.addfile(info, reader)
    return {
        "member": member,
        "rel": _logical_name(file, home),
        "sha256": reader.digest.hexdigest(),
        "size": size,
        "mode": mode,
    }


def _write_archive(fd: int, files: list[Path], home: Path) -> None:
    with os.fdopen(fd, "wb") as raw:
        with tarfile.open(fileobj=raw, mode="w:gz") as tar:
            entries = [
                _add_file(tar, file, f"files/{index}", home) for index, file in enumerate(files)
            ]
            manifest = {"version": MANIFEST_VERSION, "files": entries}
            data = json.dumps(manifest, indent=2).encode()
            if len(data) > MAX_MANIFEST_BYTES:
                raise BackupError("arquivos demais para um backup só: o manifesto passou do limite")
            info = tarfile.TarInfo(MANIFEST)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        flush_to_disk(raw)


def _found(paths: Paths, sources: list[Path]) -> tuple[list[Path], list[str]]:
    env_dir = (paths.config_dir / "projetos").resolve()
    return _collect(sources, mesh_files(paths).key.resolve(), env_dir)


def everyday(paths: Paths) -> list[Path]:
    """O que o backup guarda sem ninguém pedir. O que tem senha fica fora: LEFT_OUT."""
    agents = (paths.state_dir / "agentes.json", paths.data_dir / "agentes")
    return [paths.config_dir, paths.state_file, *(path for path in agents if path.exists())]


def anything(paths: Paths, sources: list[Path]) -> bool:
    return bool(_found(paths, sources)[0])


def create_backup(paths: Paths, sources: list[Path], now: datetime | None = None) -> BackupResult:
    files, skipped = _found(paths, sources)
    if not files:
        raise BackupError("nada para salvar: nenhuma das origens tem arquivo")
    if len(files) > MAX_FILES:
        raise BackupError(f"{len(files)} arquivos: o máximo por backup é {MAX_FILES}")
    try:
        _check_overlaps([PurePosixPath(_logical_name(file, paths.home)) for file in files])
    except BackupError as exc:  # a:b e a_b viram o mesmo nome portátil
        raise BackupError(f"não daria para restaurar; renomeie um dos arquivos: {exc}") from exc
    _private_dir(paths.backup_dir)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    # Com o relógio atrasado, o backup novo pareceria o mais velho e o prune o apagaria.
    stamp = max([stamp, *(_archive_key(path)[0] for path in list_backups(paths)[-1:])])
    fd, tmp = tempfile.mkstemp(dir=paths.backup_dir, prefix=".backup-", suffix=".tmp")
    archive: Path | None = None
    try:
        _write_archive(fd, files, paths.home)
        os.chmod(tmp, PRIVATE_FILE)
        archive = _reserve_archive(paths.backup_dir, stamp)
        os.replace(tmp, archive)
        sidecar = _sidecar(archive)
        _write_private(sidecar, f"{_sha256_file(archive)}  {archive.name}\n")
        flush_folder(paths.backup_dir)
        problems = verify_backup(archive)
        if problems:
            raise BackupError("verificação final do backup falhou: " + "; ".join(problems))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        if archive is not None:
            archive.unlink(missing_ok=True)
            _sidecar(archive).unlink(missing_ok=True)
        raise
    return BackupResult(archive, len(files), [printable(note, MAX_MESSAGE) for note in skipped])


def _read_manifest(tar: tarfile.TarFile) -> list[dict]:
    try:
        if tar.getmember(MANIFEST).size > MAX_MANIFEST_BYTES:
            raise BackupError("manifesto grande demais")
        raw = tar.extractfile(MANIFEST)
        data = json.loads(raw.read(MAX_MANIFEST_BYTES)) if raw else None
    except (KeyError, ValueError, RecursionError) as exc:
        raise BackupError("manifesto ausente ou ilegível") from exc
    if not isinstance(data, dict) or data.get("version") != MANIFEST_VERSION:
        raise BackupError("versão de manifesto desconhecida")
    entries = data.get("files")
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise BackupError("manifesto sem lista de arquivos válida")
    return entries


def _member_hash(tar: tarfile.TarFile, member: str) -> str | None:
    if not MEMBER_RE.match(member):
        return None
    try:
        info = tar.getmember(member)
    except KeyError:
        return None
    # O ryx só grava arquivo comum. Um esparso de poucos bytes seria lido como terabytes de zeros.
    if not info.isreg() or info.issparse():
        return None
    handle = tar.extractfile(info)
    return None if handle is None else _sha256(handle)


def _check_sidecar(archive: Path, raw: IO[bytes]) -> list[str]:
    sidecar = _sidecar(archive)
    if not sidecar.is_file():
        return ["sem arquivo .sha256 ao lado"]
    try:
        with sidecar.open("rb") as handle:
            expected = handle.read(MAX_SIDECAR_BYTES).decode("utf-8").split()[0:1]
        actual = _sha256(raw)
    except (OSError, ValueError) as exc:
        return [f"arquivo .sha256 ilegível: {exc}"]
    return [] if expected == [actual] else ["SHA-256 do arquivo não confere com o .sha256"]


def _verify_open(archive: Path, raw: IO[bytes]) -> tuple[list[str], list[dict]]:
    """Problemas achados e o manifesto que foi conferido."""
    problems = _check_sidecar(archive, raw)
    entries: list[dict] = []
    raw.seek(0)
    try:
        with _open_archive(raw) as tar:
            entries = _read_manifest(tar)
            hashes: dict[str, str | None] = {}  # citar o mesmo membro mil vezes não lê mil vezes
            for entry in entries:
                member = str(entry.get("member", ""))
                if member not in hashes:
                    hashes[member] = _member_hash(tar, member)
                actual = hashes[member]
                if actual is None:
                    problems.append(f"{member}: ausente ou nome inválido")
                elif actual != entry.get("sha256"):
                    problems.append(f"{member}: conteúdo difere do manifesto")
    except (*READ_ERRORS, OSError, ValueError, RecursionError, BackupError) as exc:
        problems.append(f"arquivo ilegível: {exc}")
    return [printable(problem, MAX_MESSAGE) for problem in problems], entries


def verify_backup(archive: Path) -> list[str]:
    """Lista de problemas; vazia significa íntegro."""
    if not archive.is_file():
        return [f"{archive.name}: arquivo não existe"]
    try:
        with archive.open("rb") as raw:
            return _verify_open(archive, raw)[0]
    except OSError as exc:
        return [f"arquivo ilegível: {exc}"]


def _entry_mode(entry: dict) -> int:
    try:
        return int(entry.get("mode", 0o600)) & 0o777
    except (TypeError, ValueError, OverflowError) as exc:
        raise BackupError(f"modo inválido no manifesto: {entry.get('mode')!r}") from exc


def _check_overlaps(rels: list[PurePosixPath]) -> None:
    """Dois itens não podem cair no mesmo destino nem um dentro do outro (a e a/b)."""
    exact: set[PurePosixPath] = set()
    for rel in rels:
        if rel in exact:
            raise BackupError(f"destino repetido no backup: {rel}")
        exact.add(rel)
    for rel in rels:
        for parent in rel.parents:
            if parent in exact:
                raise BackupError(
                    f"destino aninhado em outro item do backup: {rel} dentro de {parent}"
                )


def _plan_restore(entries: list[dict], dest: Path) -> list[tuple[dict, Path]]:
    plan = []
    rels = []
    for entry in entries:
        try:
            rel = safe_relative(str(entry["rel"]))
        except (KeyError, ValueError) as exc:
            raise BackupError(f"caminho recusado no manifesto: {exc}") from exc
        target = dest / rel
        if not inside(dest, target):
            raise BackupError(f"caminho sairia do destino: {entry['rel']}")
        _entry_mode(entry)
        plan.append((entry, target))
        rels.append(rel)
    _check_overlaps(rels)
    return plan


def _open_folder(root: Path, parts: tuple[str, ...]) -> int:
    """Desce de `root` criando o que falta, sem seguir link nenhum. Quem chama fecha."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    for part in parts:
        try:
            try:
                os.mkdir(part, dir_fd=fd)
            except FileExistsError:
                pass
            child = os.open(part, flags, dir_fd=fd)
        except OSError as exc:
            raise BackupError(f"não consegui entrar em {part!r} no destino: {exc}") from exc
        finally:
            os.close(fd)
        fd = child
    return fd


def _put_file(
    folder: str, fd: int | None, name: str, source: IO[bytes], entry: dict, overwrite: bool
) -> None:
    """Grava num temporário, confere o hash e só então põe no lugar. Com `fd`, `folder` é ""."""
    tmp, target = f"{folder}.restore-{secrets.token_hex(8)}", folder + name
    create = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    out_fd = os.open(tmp, create | getattr(os, "O_BINARY", 0), PRIVATE_FILE, dir_fd=fd)
    reserved = False
    try:
        with os.fdopen(out_fd, "wb") as out:
            reader = _HashingReader(source)
            for chunk in iter(lambda: reader.read(CHUNK), b""):
                out.write(chunk)
            if reader.digest.hexdigest() != entry.get("sha256"):
                raise BackupError(f"{entry['member']}: o backup mudou durante a restauração")
            if fd is not None:
                os.fchmod(out.fileno(), _entry_mode(entry))
        if fd is None:
            os.chmod(tmp, _entry_mode(entry))
        if not overwrite:
            # Reserva o nome: arquivo que apareceu depois da conferência não é apagado.
            try:
                os.close(os.open(target, create, PRIVATE_FILE, dir_fd=fd))
            except FileExistsError as exc:
                raise BackupError(f"apareceu durante a restauração: {name}") from exc
            reserved = True
        os.replace(tmp, target, src_dir_fd=fd, dst_dir_fd=fd)
    except BaseException:
        os.unlink(tmp, dir_fd=fd)
        if reserved:
            os.unlink(target, dir_fd=fd)
        raise


def _restore_one(root: Path, target: Path, source: IO[bytes], entry: dict, overwrite: bool) -> None:
    # Link que já existia e aponta para dentro do destino continua valendo: resolve antes de descer.
    parent = target.parent.resolve()
    if not inside(root, parent):
        raise BackupError(f"caminho sairia do destino: {entry['rel']}")
    if not FOLLOWS_NO_LINK:
        parent.mkdir(parents=True, exist_ok=True)
        _put_file(str(parent) + os.sep, None, target.name, source, entry, overwrite)
        return
    fd = _open_folder(root, parent.relative_to(root).parts)
    try:
        _put_file("", fd, target.name, source, entry, overwrite)
    finally:
        os.close(fd)


def _obstacle(target: Path) -> Path | None:
    """O que nem `--overwrite` tira do caminho: pasta no lugar do arquivo, ou arquivo como pasta."""
    if target.is_dir():
        return target
    nearest = next(parent for parent in target.parents if parent.exists())
    return None if nearest.is_dir() else nearest


def _restore_all(
    tar: tarfile.TarFile, entries: list[dict], dest: Path, overwrite: bool
) -> list[Path]:
    plan = _plan_restore(entries, dest)
    blocked = [str(path) for _, t in plan if (path := _obstacle(t)) is not None]
    if blocked:
        raise BackupError("arquivo e pasta se chocam no destino: " + ", ".join(blocked))
    conflicts = [str(t) for _, t in plan if os.path.lexists(t)]
    if conflicts and not overwrite:
        raise BackupError("já existe (use --overwrite): " + ", ".join(conflicts))
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    total = sum(tar.getmember(entry["member"]).size for entry, _ in plan)
    if total > shutil.disk_usage(root).free:
        raise BackupError(f"sem espaço no destino: o backup precisa de {total} bytes")
    written = []
    for entry, target in plan:
        source = tar.extractfile(entry["member"])
        if source is None:
            raise BackupError(f"{entry['member']}: não é arquivo")
        _restore_one(root, target, source, entry, overwrite)
        written.append(target)
    return written


def restore_backup(archive: Path, dest: Path, overwrite: bool = False) -> list[Path]:
    """Restaura sob `dest`. Nada é gravado se houver problema ou conflito.

    O arquivo é aberto uma vez só e vale o manifesto que foi conferido: trocar ou reescrever o
    backup depois da conferência não muda o que é gravado.
    """
    if not archive.is_file():
        raise BackupError(f"backup não passou na verificação: {archive.name}: arquivo não existe")
    with archive.open("rb") as raw:
        problems, entries = _verify_open(archive, raw)
        if problems:
            raise BackupError("backup não passou na verificação: " + "; ".join(problems))
        raw.seek(0)
        try:
            with _open_archive(raw) as tar:
                return _restore_all(tar, entries, dest, overwrite)
        except (*READ_ERRORS, KeyError) as exc:
            raise BackupError(f"o backup mudou durante a restauração: {exc}") from exc


def _archive_key(path: Path) -> tuple[str, int]:
    """(carimbo, contador): o arquivo sem contador é o 1º, `-2` o 2º, `-10` o 10º do segundo."""
    match = NAME_RE.match(path.name)
    return (match.group(1), int(match.group(2) or 1)) if match else ("", 0)


def list_backups(paths: Paths) -> list[Path]:
    """Do mais antigo para o mais novo."""
    if not paths.backup_dir.is_dir():
        return []
    found = (p for p in paths.backup_dir.iterdir() if NAME_RE.match(p.name) and p.is_file())
    return sorted(found, key=_archive_key)


def prune_backups(paths: Paths, keep: int) -> list[Path]:
    """Remove os mais antigos além de `keep` (e os .sha256 deles). Devolve o que removeu.

    Arquivo vazio é nome reservado por um backup em curso ou morto no meio: não conta em `keep`.
    """
    archives = list_backups(paths)
    cut, kept = len(archives), 0
    while cut and kept < keep:
        cut -= 1
        kept += archives[cut].stat().st_size > 0
    old = archives[:cut]
    for archive in old:
        archive.unlink(missing_ok=True)
        _sidecar(archive).unlink(missing_ok=True)
    return old
