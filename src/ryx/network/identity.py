"""Quem é este aparelho na rede: o par ed25519 próprio do ryx e a leitura de chave pública.

O par é separado da chave pessoal e gerado pelo `ssh-keygen` (ADR-0004).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import secrets
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ryx.core.paths import Paths, mesh_files
from ryx.core.registry import Context
from ryx.core.state import save_state
from ryx.network.errors import MeshError, StoreError
from ryx.network.meshstore import MESH_VERSION, Runner, locked, read_json

# Onde o sshd costuma guardar a chave de host ed25519 (Linux e Termux).
HOST_KEY_CANDIDATES = ("/etc/ssh/ssh_host_ed25519_key.pub", "etc/ssh/ssh_host_ed25519_key.pub")


def _host_key_files(ctx: Context) -> list[Path]:
    found = [Path(HOST_KEY_CANDIDATES[0])]
    prefix = ctx.platform.prefix if ctx.platform.is_termux else None
    if prefix:
        found.insert(0, Path(prefix) / HOST_KEY_CANDIDATES[1])
    return found


def host_key(ctx: Context) -> PublicKey | None:
    for path in _host_key_files(ctx):
        try:
            return parse_public_key(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, MeshError):
            continue
    return None


KEY_TYPE = "ssh-ed25519"
ED25519_KEY_BYTES = 32
KEYGEN_TIMEOUT_S = 30
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no Windows, sem janela preta a cada chamada
NODE_ID_RE = re.compile(r"^[0-9a-f]{16}$")


def _run(argv: list[str], timeout: float, **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        argv,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        creationflags=QUIET,
        **kwargs,
    )


def _read_string(blob: bytes, offset: int) -> tuple[bytes, int]:
    if offset + 4 > len(blob):
        raise MeshError("chave pública truncada")
    size = int.from_bytes(blob[offset : offset + 4], "big")
    end = offset + 4 + size
    if end > len(blob):
        raise MeshError("chave pública truncada")
    return blob[offset + 4 : end], end


@dataclass(frozen=True)
class PublicKey:
    """Chave ed25519 no formato do OpenSSH, sem o comentário (que é texto livre do outro lado)."""

    blob: bytes

    @property
    def line(self) -> str:
        return f"{KEY_TYPE} {base64.b64encode(self.blob).decode('ascii')}"

    @property
    def fingerprint(self) -> str:
        """Mesmo formato do `ssh-keygen -l -E sha256`: SHA256:<base64 sem '='>."""
        digest = hashlib.sha256(self.blob).digest()
        return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def parse_public_key(text: str) -> PublicKey:
    """Aceita só `ssh-ed25519 <base64> [comentário]` numa linha; confere a estrutura do blob."""
    text = text.strip()  # o .pub do ssh-keygen termina em \n
    if any(ch in text for ch in "\r\n\x00"):
        raise MeshError("chave pública precisa estar numa linha só")
    parts = text.split()
    if len(parts) < 2:
        raise MeshError("chave pública incompleta (esperado: ssh-ed25519 AAAA…)")
    if parts[0] != KEY_TYPE:
        raise MeshError(f"só chaves {KEY_TYPE} são aceitas (recebido: {parts[0][:20]!r})")
    try:
        blob = base64.b64decode(parts[1], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise MeshError("chave pública com base64 inválido") from exc
    kind, offset = _read_string(blob, 0)
    key, offset = _read_string(blob, offset)
    if kind != KEY_TYPE.encode() or len(key) != ED25519_KEY_BYTES or offset != len(blob):
        raise MeshError("chave pública não é uma ed25519 válida")
    return PublicKey(blob)


@dataclass(frozen=True)
class Identity:
    node_id: str
    key: PublicKey
    created_at: str


def load_identity(paths: Paths) -> Identity | None:
    files = mesh_files(paths)
    data = read_json(files.node, "identidade do nó")
    if data is None:
        return None
    node_id = data.get("node_id") if isinstance(data, dict) else None
    if not isinstance(node_id, str) or not NODE_ID_RE.fullmatch(node_id):
        raise StoreError(files.node, "identidade do nó", "node_id inválido")
    try:
        key = parse_public_key(files.pub.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, MeshError) as exc:
        raise StoreError(files.pub, "chave pública do nó", exc) from exc
    if not files.key.is_file():
        raise StoreError(files.key, "chave privada do nó", "ausente")
    return Identity(node_id, key, str(data.get("created_at", "")))


def create_identity(paths: Paths, runner: Runner = _run) -> Identity:
    """Gera a identidade do nó. Idempotente: se já existe, devolve a existente."""
    current = load_identity(paths)
    if current is not None:
        return current
    with locked(mesh_files(paths)):
        # De novo, com a trava: outro processo pode ter criado enquanto este esperava.
        return load_identity(paths) or _generate_identity(paths, runner)


def _generate_identity(paths: Paths, runner: Runner) -> Identity:
    files = mesh_files(paths)
    if files.key.exists() or files.pub.exists():
        raise MeshError(f"chave sem node.json em {files.root}: mova os arquivos e rode de novo")
    node_id = secrets.token_hex(8)
    argv = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"ryx-node-{node_id}"]
    try:
        done = runner([*argv, "-f", str(files.key)], timeout=KEYGEN_TIMEOUT_S)
    except FileNotFoundError as exc:
        raise MeshError("ssh-keygen não encontrado (no Termux: pkg install openssh)") from exc
    except subprocess.TimeoutExpired as exc:
        raise MeshError("ssh-keygen não respondeu") from exc
    if done.returncode != 0 or not files.key.is_file():
        raise MeshError(f"ssh-keygen falhou: {(done.stderr or '').strip()[:200]}")
    os.chmod(files.key, 0o600)
    created = datetime.now(UTC).isoformat(timespec="seconds")
    save_state(files.node, {"version": MESH_VERSION, "node_id": node_id, "created_at": created})
    identity = load_identity(paths)
    assert identity is not None  # acabou de ser gravada  # noqa: S101
    return identity
