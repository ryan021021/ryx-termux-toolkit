"""Mesh v1 pelo OpenSSH (ADR-0004).

- Identidade: par ed25519 próprio do ryx (separado da chave pessoal), gerado pelo `ssh-keygen`.
- Pareamento: o usuário confere a impressão digital nos dois aparelhos; o par só entra se a
  impressão digital digitada bater com a da chave recebida (M1).
- Autorização: uma linha por par no `authorized_keys`, dentro de um bloco gerenciado, com
  `restrict,command="… node rpc --peer ID"`: o par nunca escolhe o comando (M4).
- Revogação: tira a linha e marca o par como REVOKED; o RPC recusa par revogado mesmo se a linha
  voltar à mão (M2).
- RPC: uma mensagem JSON por conexão, tamanho máximo, esquema fechado, janela de tempo e nonce
  de uso único por par (M3, M5). `ping` e `status` respondem aqui; os outros tipos vêm de
  `mesh_tasks.handlers`.

Só biblioteca padrão; `ssh-keygen` e `ssh` são as únicas ferramentas externas.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ryx.locks import KERNEL_LOCK, LockBusy, exclusive
from ryx.paths import Paths
from ryx.state import flush_folder, flush_to_disk, save_state

MESH_VERSION = 1
MAX_MESSAGE_BYTES = 64 * 1024
CLOCK_SKEW_S = 120
NONCE_TTL_S = 2 * CLOCK_SKEW_S
# Tipo → campos obrigatórios de `body`. Tupla vazia: a mensagem não leva `body`.
MESSAGE_BODY: dict[str, tuple[str, ...]] = {
    "ping": (),
    "status": (),
    "capabilities": (),
    "submit": ("key", "kind", "args"),
}
MESSAGE_TYPES = tuple(MESSAGE_BODY)
READ_TYPES = tuple(kind for kind, fields in MESSAGE_BODY.items() if not fields)
PRINTABLE_LIMIT = 300
KEY_TYPE = "ssh-ed25519"
ED25519_KEY_BYTES = 32
TRUST_STATES = ("AUTHORIZED", "REVOKED")
START = "# >>> ryx mesh >>>"
END = "# <<< ryx mesh <<<"
KEYGEN_TIMEOUT_S = 30
CALL_TIMEOUT_S = 30
LOCK_WAIT_S = 1.0
LOCK_STALE_S = 30  # só onde não há flock

NODE_ID_RE = re.compile(r"^[0-9a-f]{16}$")
NONCE_RE = re.compile(r"^[0-9a-f]{32}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
SAFE_PATH_RE = re.compile(r"^/[A-Za-z0-9/._+-]+$")
# Variáveis que o comando forçado repassa (o sshd não herda o ambiente de quem pareou).
FORWARDED_ENV = ("RYX_HOME", "PYTHONPATH")

Clock = Callable[[], float]
Runner = Callable[..., "subprocess.CompletedProcess[str]"]
Handler = Callable[[str, Mapping[str, Any], Mapping[str, Any]], dict[str, Any]]


class MeshError(RuntimeError):
    """Erro do mesh que o usuário resolve; a mensagem diz o motivo."""


class MeshBusy(MeshError):
    """Recusa passageira: a resposta sai com `retry` e quem enviou pode repetir."""


class StoreError(MeshError):
    """Um arquivo do mesh deste nó está ilegível: `what` diz qual, sem o caminho."""

    def __init__(self, path: Path, what: str, detail: object) -> None:
        super().__init__(
            f"{path}: {what} ilegível ({detail}). Restaure de um backup ou tire o arquivo do lugar."
        )
        self.what = what


class LinkError(MeshError):
    """O par não respondeu ou respondeu algo que não é do protocolo: não se sabe se ele agiu."""


class RefusedError(LinkError):
    """O par respondeu, mas recusou antes de ler a mensagem (relógio, revogação, formato)."""


def printable(value: object) -> str:
    """Texto que veio de outro nó, sem caracteres de controle (não mexe no terminal nem no log)."""
    text = "".join(ch if ch.isprintable() else "?" for ch in str(value)[: PRINTABLE_LIMIT + 1])
    return text if len(text) <= PRINTABLE_LIMIT else text[:PRINTABLE_LIMIT] + "…"


def _run(argv: list[str], timeout: float, **kwargs: Any) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        argv, capture_output=True, text=True, check=False, timeout=timeout, **kwargs
    )


# ---------------------------------------------------------------- chaves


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


# ---------------------------------------------------------------- arquivos


@dataclass(frozen=True)
class MeshFiles:
    root: Path

    @property
    def key(self) -> Path:
        return self.root / "id_ed25519"

    @property
    def pub(self) -> Path:
        return self.root / "id_ed25519.pub"

    @property
    def node(self) -> Path:
        return self.root / "node.json"

    @property
    def peers(self) -> Path:
        return self.root / "peers.json"

    @property
    def nonces(self) -> Path:
        return self.root / "nonces.json"

    @property
    def known_hosts(self) -> Path:
        return self.root / "known_hosts"

    @property
    def lock(self) -> Path:
        return self.root / "mesh.lock"


def mesh_files(paths: Paths) -> MeshFiles:
    return MeshFiles(paths.state_dir / "mesh")


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def read_json(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:
        raise StoreError(path, what, exc) from exc


def _drop_stale_lock(lock: Path) -> None:
    """Sem flock (Windows), trava de processo morto só sai pela idade do arquivo."""
    try:
        if time.time() - lock.stat().st_mtime > LOCK_STALE_S:
            lock.unlink(missing_ok=True)
    except OSError:
        pass


@contextmanager
def locked(files: MeshFiles) -> Iterator[None]:
    """Um processo por vez: o nonce e os pares nunca são gravados por dois ao mesmo tempo."""
    _private_dir(files.root)
    if not KERNEL_LOCK:
        _drop_stale_lock(files.lock)
    try:
        with exclusive(files.lock, LOCK_WAIT_S):
            yield
    except LockBusy as exc:
        raise MeshBusy(f"mesh ocupado por outro processo ({files.lock}); tente de novo") from exc


# ---------------------------------------------------------------- identidade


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
    if not isinstance(node_id, str) or not NODE_ID_RE.match(node_id):
        raise MeshError(f"{files.node}: node_id inválido")
    try:
        key = parse_public_key(files.pub.read_text(encoding="utf-8"))
    except OSError as exc:
        raise MeshError(f"chave pública do nó ausente: {files.pub}") from exc
    if not files.key.is_file():
        raise MeshError(f"chave privada do nó ausente: {files.key}")
    return Identity(node_id, key, str(data.get("created_at", "")))


def create_identity(paths: Paths, runner: Runner = _run) -> Identity:
    """Gera a identidade do nó. Idempotente: se já existe, devolve a existente."""
    current = load_identity(paths)
    if current is not None:
        return current
    files = mesh_files(paths)
    _private_dir(files.root)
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


# ---------------------------------------------------------------- pares


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int
    user: str
    host_key: PublicKey


def make_endpoint(host: str, port: int, user: str, host_key: str) -> Endpoint:
    if not HOST_RE.match(host):
        raise MeshError(f"host inválido: {host!r}")
    if not 1 <= port <= 65535:
        raise MeshError(f"porta inválida: {port}")
    if not USER_RE.match(user):
        raise MeshError(f"usuário inválido: {user!r}")
    return Endpoint(host, port, user, parse_public_key(host_key))


def load_peers(paths: Paths) -> dict[str, dict[str, Any]]:
    files = mesh_files(paths)
    data = read_json(files.peers, "lista de pares")
    if data is None:
        return {}
    if not isinstance(data, dict) or data.get("version") != MESH_VERSION:
        raise StoreError(files.peers, "lista de pares", "formato ou versão desconhecidos")
    peers = data.get("peers")
    if not isinstance(peers, dict):
        raise StoreError(files.peers, "lista de pares", "'peers' precisa ser um objeto")
    for peer_id, peer in peers.items():
        ok = (
            NODE_ID_RE.match(peer_id)
            and isinstance(peer, dict)
            and peer.get("state") in TRUST_STATES
            and isinstance(peer.get("key"), str)
            and isinstance(peer.get("name"), str)
        )
        if not ok:
            raise StoreError(files.peers, "lista de pares", f"par {peer_id!r} inválido")
    return peers


def save_peers(paths: Paths, peers: dict[str, dict[str, Any]]) -> None:
    save_state(mesh_files(paths).peers, {"version": MESH_VERSION, "peers": peers})


def _now_iso(now: Clock) -> str:
    return datetime.fromtimestamp(now(), UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class PairPlan:
    peer_id: str
    name: str
    key: PublicKey
    endpoint: Endpoint | None
    replaces: str | None  # estado anterior do mesmo par, se houver


def plan_pair(
    paths: Paths,
    peer_id: str,
    name: str,
    key_text: str,
    fingerprint: str,
    endpoint: Endpoint | None = None,
) -> PairPlan:
    """Valida tudo antes de gravar. A impressão digital digitada bate com a da chave (M1)."""
    if not NODE_ID_RE.match(peer_id):
        raise MeshError(f"id de nó inválido: {peer_id!r} (16 caracteres hexadecimais)")
    if not NAME_RE.match(name):
        raise MeshError(f"nome inválido: {name!r} (minúsculas, números e '-')")
    key = parse_public_key(key_text)
    if fingerprint.strip() != key.fingerprint:
        raise MeshError(
            f"impressão digital não confere: digitada {fingerprint.strip()!r}, "
            f"a chave recebida tem {key.fingerprint}. Não pareie."
        )
    own = load_identity(paths)
    if own is None:
        raise MeshError("este nó ainda não tem identidade: rode ryx node init --apply")
    if peer_id == own.node_id or key.blob == own.key.blob:
        raise MeshError("um nó não pode parear consigo mesmo")
    peers = load_peers(paths)
    for other_id, other in peers.items():
        if other_id != peer_id and other["key"] == key.line and other["state"] == "AUTHORIZED":
            raise MeshError(f"essa chave já pertence ao par {other_id} ({other['name']})")
    previous = peers.get(peer_id, {}).get("state")
    return PairPlan(peer_id, name, key, endpoint, previous)


def forced_command(
    env: Mapping[str, str] | None = None,
    python: str | None = None,
    env_bin: str | None = None,
) -> str:
    """Comando que o sshd roda para o par. Só caminhos sem espaço, aspas ou `$` entram na linha.

    O sshd não repassa o ambiente de quem pareou; RYX_HOME e PYTHONPATH vão fixos na linha.
    """
    env = os.environ if env is None else env
    python = python or sys.executable
    if not SAFE_PATH_RE.match(python):
        raise MeshError(
            f"caminho do python com caractere não aceito no authorized_keys: {python!r}"
        )
    prefix = []
    for name in FORWARDED_ENV:
        value = env.get(name)
        if value:
            if not all(SAFE_PATH_RE.match(part) for part in value.split(":")):
                raise MeshError(f"{name} com caractere não aceito no authorized_keys: {value!r}")
            prefix.append(f"{name}={value}")
    head: list[str] = []
    if prefix:
        env_bin = env_bin or shutil.which("env") or ""
        if not SAFE_PATH_RE.match(env_bin):
            raise MeshError("comando env não encontrado num caminho aceito")
        head = [env_bin, *prefix]
    return " ".join([*head, python, "-P", "-m", "ryx", "node", "rpc"])


def authorized_line(peer_id: str, key: PublicKey, command: str) -> str:
    return f'restrict,command="{command} --peer {peer_id}" {key.line} ryx-peer-{peer_id}'


def render_block(peers: Mapping[str, Mapping[str, Any]], command: str) -> str:
    lines = [START, "# Gerenciado pelo ryx (ryx node pair/revoke); não edite dentro do bloco."]
    for peer_id in sorted(peers):
        peer = peers[peer_id]
        if peer["state"] == "AUTHORIZED":
            lines.append(authorized_line(peer_id, parse_public_key(peer["key"]), command))
    lines.append(END)
    return "\n".join(lines) + "\n"


def _replace_block(text: str, block: str | None) -> str:
    starts, ends = text.count(START), text.count(END)
    if starts == 0 and ends == 0:
        if block is None:
            return text
        separator = "" if not text or text.endswith("\n") else "\n"
        return text + separator + block
    if starts != 1 or ends != 1 or text.index(START) > text.index(END):
        raise MeshError("marcadores do ryx mesh quebrados no authorized_keys; corrija à mão")
    begin = text.index(START)
    finish = text.index(END) + len(END)
    if text[finish : finish + 1] == "\n":
        finish += 1
    return text[:begin] + (block or "") + text[finish:]


def authorized_keys_path(home: Path) -> Path:
    return home / ".ssh" / "authorized_keys"


def _write_authorized_keys(paths: Paths, home: Path, block: str | None) -> Path | None:
    """Reescreve só o bloco do ryx. Recusa link simbólico; guarda cópia antes; modo 0600."""
    ssh_dir = home / ".ssh"
    target = authorized_keys_path(home)
    for path in (ssh_dir, target):
        if path.is_symlink():
            raise MeshError(f"{path} é link simbólico: o ryx não grava através dele")
    if not ssh_dir.exists():
        ssh_dir.mkdir(mode=0o700)
    old = target.read_text(encoding="utf-8") if target.exists() else ""
    new = _replace_block(old, block)
    if new == old:
        return None
    files = mesh_files(paths)
    backup = None
    if old:
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        backup = files.root / f"authorized_keys.{stamp}.bak"
        save_text_private(backup, old)
    save_text_private(target, new)
    return backup


def save_text_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.ryx-tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            flush_to_disk(handle)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    flush_folder(path.parent)


def _known_hosts_text(peers: Mapping[str, Mapping[str, Any]]) -> str:
    lines = []
    for peer_id in sorted(peers):
        peer = peers[peer_id]
        endpoint = peer.get("endpoint")
        if peer["state"] != "AUTHORIZED" or not isinstance(endpoint, dict):
            continue
        host, port = endpoint["host"], endpoint["port"]
        where = host if port == 22 else f"[{host}]:{port}"
        lines.append(f"{where} {endpoint['host_key']}")
    return "\n".join(lines) + ("\n" if lines else "")


def _sync(paths: Paths, home: Path, peers: dict[str, dict[str, Any]], command: str) -> Path | None:
    save_peers(paths, peers)
    save_text_private(mesh_files(paths).known_hosts, _known_hosts_text(peers))
    authorized = any(p["state"] == "AUTHORIZED" for p in peers.values())
    return _write_authorized_keys(paths, home, render_block(peers, command) if authorized else None)


def apply_pair(
    paths: Paths, home: Path, plan: PairPlan, command: str, now: Clock = time.time
) -> Path | None:
    """Grava o par e reescreve o bloco. Devolve a cópia do authorized_keys anterior, se houve."""
    files = mesh_files(paths)
    with locked(files):
        peers = load_peers(paths)
        record: dict[str, Any] = {
            "name": plan.name,
            "key": plan.key.line,
            "fingerprint": plan.key.fingerprint,
            "state": "AUTHORIZED",
            "paired_at": _now_iso(now),
        }
        if plan.endpoint is not None:
            record["endpoint"] = {
                "host": plan.endpoint.host,
                "port": plan.endpoint.port,
                "user": plan.endpoint.user,
                "host_key": plan.endpoint.host_key.line,
            }
        peers[plan.peer_id] = record
        return _sync(paths, home, peers, command)


def revoke(
    paths: Paths, home: Path, peer_id: str, command: str, now: Clock = time.time
) -> Path | None:
    files = mesh_files(paths)
    with locked(files):
        peers = load_peers(paths)
        peer = peers.get(peer_id)
        if peer is None:
            raise MeshError(f"par desconhecido: {peer_id}")
        repeated = peer["state"] == "REVOKED"
        if not repeated:
            peer["state"] = "REVOKED"
            peer["revoked_at"] = _now_iso(now)
            peer.pop("endpoint", None)
            peer.pop("grants", None)
        # Revogação cortada no meio deixa a linha do par: repetir o comando termina o serviço.
        backup = _sync(paths, home, peers, command)
        if repeated and backup is None:
            raise MeshError(f"par já revogado: {peer_id}")
        return backup


# ---------------------------------------------------------------- RPC (lado que recebe)


def _reply(nonce: object, ok: bool, body: Any, retry: bool = False) -> dict[str, Any]:
    reply: dict[str, Any] = {"v": MESH_VERSION, "id": nonce if isinstance(nonce, str) else None}
    reply["ok"] = ok
    reply["result" if ok else "error"] = body
    if retry:
        reply["retry"] = True
    return reply


def _validate_message(raw: bytes, now: float) -> dict[str, Any]:
    if len(raw) > MAX_MESSAGE_BYTES:
        raise MeshError(f"mensagem grande demais (máximo {MAX_MESSAGE_BYTES} bytes)")
    try:
        message = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise MeshError("mensagem não é JSON válido") from exc
    if not isinstance(message, dict) or set(message) - {"body"} != {"v", "id", "ts", "type"}:
        raise MeshError("mensagem precisa ter exatamente: v, id, ts, type (e body, se o tipo usa)")
    if message["v"] != MESH_VERSION or isinstance(message["v"], bool):
        raise MeshError(f"versão de protocolo não suportada: {message['v']!r}")
    if not isinstance(message["id"], str) or not NONCE_RE.match(message["id"]):
        raise MeshError("id da mensagem inválido (32 caracteres hexadecimais)")
    ts = message["ts"]
    if isinstance(ts, bool) or not isinstance(ts, int):
        raise MeshError("ts precisa ser inteiro (segundos desde 1970)")
    if abs(now - ts) > CLOCK_SKEW_S:
        raise MeshError(f"mensagem fora da janela de tempo (±{CLOCK_SKEW_S}s)")
    kind = message["type"]
    if not isinstance(kind, str) or kind not in MESSAGE_BODY:
        raise MeshError(f"tipo de mensagem não permitido: {printable(repr(kind))}")
    fields = MESSAGE_BODY[kind]
    if not fields:
        if "body" in message:
            raise MeshError(f"mensagem {kind} não leva body")
        return message
    body = message.get("body")
    if not isinstance(body, dict) or set(body) != set(fields):
        raise MeshError(f"body de {kind} precisa ter exatamente: {', '.join(fields)}")
    return message


def _consume_nonce(files: MeshFiles, peer_id: str, nonce: str, now: float) -> None:
    what = "registro de nonces"
    data = read_json(files.nonces, what)
    seen: dict[str, dict[str, int]] = {} if data is None else data
    # Estragado, recusa: começar um vazio aceitaria de novo as mensagens dos últimos minutos.
    if not isinstance(seen, dict) or not all(isinstance(v, dict) for v in seen.values()):
        raise StoreError(files.nonces, what, "formato desconhecido")
    mine = {
        n: ts
        for n, ts in seen.get(peer_id, {}).items()
        if isinstance(ts, int) and ts >= now - NONCE_TTL_S
    }
    if nonce in mine:
        raise MeshError("mensagem repetida (replay): id já usado")
    mine[nonce] = int(now)
    seen[peer_id] = mine
    save_state(files.nonces, seen)


def handle_rpc(
    paths: Paths,
    peer_id: str,
    raw: bytes,
    version: str,
    now: Clock = time.time,
    handlers: Mapping[str, Handler] | None = None,
) -> dict[str, Any]:
    """Processa uma mensagem de um par. Nunca levanta exceção: erro vira resposta com ok=false."""
    files = mesh_files(paths)
    nonce: object = None
    try:
        identity = load_identity(paths)
        if identity is None:
            raise MeshError("este nó não tem identidade")
        peer = load_peers(paths).get(peer_id)
        if peer is None or peer["state"] != "AUTHORIZED":
            raise MeshError("par não autorizado")
        current = now()
        message = _validate_message(raw, current)
        nonce = message["id"]
        with locked(files):
            _consume_nonce(files, peer_id, message["id"], current)
        if message["type"] == "ping":
            return _reply(nonce, True, {"pong": True})
        if message["type"] == "status":
            return _reply(nonce, True, {"node_id": identity.node_id, "version": version})
        handler = (handlers or {}).get(message["type"])
        if handler is None:
            raise MeshError(f"este nó não atende mensagens {message['type']}")
        return _reply(nonce, True, handler(peer_id, peer, message.get("body", {})))
    except StoreError as exc:  # o par não vê o caminho; pode repetir depois do conserto
        return _reply(nonce, False, f"{exc.what} ilegível neste nó", retry=True)
    except MeshError as exc:
        return _reply(nonce, False, str(exc), retry=isinstance(exc, MeshBusy))
    except OSError as exc:  # disco cheio, sem permissão: o par recebe só o motivo, sem caminhos
        return _reply(nonce, False, f"erro de disco neste nó: {exc.strerror}", retry=True)


# ---------------------------------------------------------------- cliente


def new_message(
    kind: str, now: Clock = time.time, body: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    if kind not in MESSAGE_TYPES:
        raise MeshError(f"tipo de mensagem não permitido: {kind!r}")
    message = {"v": MESH_VERSION, "id": secrets.token_hex(16), "ts": int(now()), "type": kind}
    return message if body is None else {**message, "body": dict(body)}


def ssh_argv(paths: Paths, endpoint: Mapping[str, Any]) -> list[str]:
    """Sem config do usuário (-F /dev/null), só a chave do ryx, host key fixada no pareamento."""
    files = mesh_files(paths)
    return [
        "ssh",
        "-T",
        "-F",
        os.devnull,
        "-i",
        str(files.key),
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={files.known_hosts}",
        "-o",
        f"GlobalKnownHostsFile={os.devnull}",
        "-o",
        "ConnectTimeout=10",
        "-p",
        str(endpoint["port"]),
        "-l",
        endpoint["user"],
        "--",
        endpoint["host"],
        "ryx-rpc",
    ]


def call(
    paths: Paths,
    peer_id: str,
    kind: str,
    runner: Runner = _run,
    now: Clock = time.time,
    body: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Manda uma mensagem a um par pelo ssh e confere a resposta (mesmo id, formato esperado)."""
    peer = load_peers(paths).get(peer_id)
    if peer is None or peer["state"] != "AUTHORIZED":
        raise MeshError(f"par não autorizado: {peer_id}")
    endpoint = peer.get("endpoint")
    if not isinstance(endpoint, dict):
        raise MeshError(
            f"par {peer_id} sem endereço: pareie com --host, --port, --user e --host-key"
        )
    if load_identity(paths) is None:
        raise MeshError("este nó não tem identidade: rode ryx node init --apply")
    message = new_message(kind, now, body)
    try:
        done = runner(ssh_argv(paths, endpoint), input=json.dumps(message), timeout=CALL_TIMEOUT_S)
    except FileNotFoundError as exc:
        raise MeshError("ssh não encontrado (no Termux: pkg install openssh)") from exc
    except subprocess.TimeoutExpired as exc:
        raise LinkError(f"par {peer_id} não respondeu em {CALL_TIMEOUT_S}s") from exc
    out = (done.stdout or "").strip()
    if len(out.encode()) > MAX_MESSAGE_BYTES:
        raise LinkError("resposta grande demais")
    try:
        reply = json.loads(out) if out else None
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        lines = (done.stderr or "").strip().splitlines()
        detail = printable(lines[-1]) if lines else done.returncode
        raise LinkError(f"sem resposta válida do par (ssh: {detail})")
    if reply.get("id") is None and reply.get("ok") is False:
        raise RefusedError(f"o par recusou a mensagem: {printable(reply.get('error'))}")
    if reply.get("id") != message["id"] or reply.get("v") != MESH_VERSION:
        raise LinkError("resposta não corresponde à mensagem enviada")
    if not isinstance(reply.get("ok"), bool):
        raise LinkError("resposta sem campo ok")
    return reply
