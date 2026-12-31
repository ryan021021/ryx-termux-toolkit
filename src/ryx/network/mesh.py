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
import ipaddress
import json
import os
import re
import secrets
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from ryx.core.locks import KERNEL_LOCK, LockBusy, exclusive
from ryx.core.paths import Paths
from ryx.core.state import flush_folder, flush_to_disk, save_state
from ryx.core.text import printable

MESH_VERSION = 1
MAX_MESSAGE_BYTES = 64 * 1024
CLOCK_SKEW_S = 120
MAX_TS = 2**53  # acima disso a conta com o relógio (float) estoura
NONCE_TTL_S = 2 * CLOCK_SKEW_S
# Tipo → campos obrigatórios de `body`. Tupla vazia: a mensagem não leva `body`.
MESSAGE_BODY: dict[str, tuple[str, ...]] = {
    "ping": (),
    "status": (),
    "capabilities": (),
    "services": (),
    "service": ("name", "action"),
    "submit": ("key", "kind", "args"),
    "take": ("models", "facts", "wait"),
    "done": ("key", "ok", "text", "model"),
    "leave": (),
    "moved": ("host", "port"),
    "panel": ("port",),
    "others": (),
    "introduce": ("card",),
}
MESSAGE_TYPES = tuple(MESSAGE_BODY)
# Não levam campos, mas escrevem: um tira quem mandou do registro, o outro apresenta quem mandou.
WRITING = ("leave", "others")
READ_TYPES = tuple(kind for kind, body in MESSAGE_BODY.items() if not body and kind not in WRITING)
VPN = ipaddress.ip_network("100.64.0.0/10")  # o endereço que as VPNs entre aparelhos usam
KEY_TYPE = "ssh-ed25519"
ED25519_KEY_BYTES = 32
TRUST_STATES = ("AUTHORIZED", "REVOKED")
START = "# >>> ryx mesh >>>"
END = "# <<< ryx mesh <<<"
KEYGEN_TIMEOUT_S = 30
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no Windows, sem janela preta a cada chamada
CALL_TIMEOUT_S = 30
MAX_STDERR_BYTES = 16 * 1024
MAX_REPLY_DEPTH = 8  # a resposta mais funda do protocolo tem 4
READ_TIMEOUT_S = 10  # para a mensagem do par chegar inteira
MAX_RPC_PER_PEER = 4
LOCK_WAIT_S = 1.0
LOCK_STALE_S = 30  # só onde não há flock

NODE_ID_RE = re.compile(r"^[0-9a-f]{16}$")
NONCE_RE = re.compile(r"^[0-9a-f]{32}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
KEY_IN_LINE_RE = re.compile(rb"ssh-ed25519[ \t]+([A-Za-z0-9+/=]+)")
SAFE_PATH_RE = re.compile(r"^/[A-Za-z0-9/._+-]+$")
# Variáveis que o comando forçado repassa (o sshd não herda o ambiente de quem pareou).
FORWARDED_ENV = ("RYX_HOME", "PYTHONPATH")

Clock = Callable[[], float]
Runner = Callable[..., "subprocess.CompletedProcess[Any]"]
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


class AlreadyRevoked(MeshError):
    """O par já estava revogado e a linha dele já tinha saído."""


class SetupError(MeshError):
    """Falta algo neste nó para chamar qualquer par (ssh, identidade): nada foi enviado."""


class LinkError(MeshError):
    """O par não respondeu ou respondeu algo que não é do protocolo: não se sabe se ele agiu."""


class RefusedError(LinkError):
    """O par respondeu, mas recusou antes de ler a mensagem (relógio, revogação, formato)."""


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


class _Drain(threading.Thread):
    """Lê uma saída do processo até o teto; ao passar dele, encerra o processo."""

    def __init__(self, process: subprocess.Popen[bytes], stream: IO[bytes], limit: int) -> None:
        super().__init__(daemon=True)
        self.process, self.stream, self.limit = process, stream, limit
        self.data = b""
        self.overflow = False
        self.start()

    def run(self) -> None:
        with suppress(OSError, ValueError):  # a saída pode ser fechada quando o prazo vence
            while chunk := os.read(self.stream.fileno(), 8192):
                self.data += chunk
                if len(self.data) > self.limit:
                    self.overflow = True
                    self.process.kill()
                    return


def _exchange(argv: list[str], timeout: float, input: str) -> subprocess.CompletedProcess[bytes]:  # noqa: A002
    """Manda `input` e guarda a resposta em bytes, sem passar dos tetos nem do prazo."""
    process = subprocess.Popen(  # noqa: S603
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=QUIET,
    )
    assert process.stdin and process.stdout and process.stderr  # noqa: S101
    drains = [
        _Drain(process, process.stdout, MAX_MESSAGE_BYTES),
        _Drain(process, process.stderr, MAX_STDERR_BYTES),
    ]
    try:
        with suppress(OSError), process.stdin:  # o ssh pode ter saído antes de ler
            process.stdin.write(input.encode("utf-8"))
        process.wait(timeout=timeout)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        for drain in drains:
            drain.join(timeout=1)
            with suppress(OSError):
                drain.stream.close()
    if any(drain.overflow for drain in drains):
        raise LinkError("resposta grande demais")
    out, err = (drain.data for drain in drains)
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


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
        raise MeshBusy("mesh ocupado por outro processo; tente de novo") from exc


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


# ---------------------------------------------------------------- pares


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int
    user: str
    host_key: PublicKey


def make_endpoint(host: str, port: int, user: str, host_key: str) -> Endpoint:
    if not HOST_RE.fullmatch(host):
        raise MeshError(f"host inválido: {host!r}")
    if not 1 <= port <= 65535:
        raise MeshError(f"porta inválida: {port}")
    if not USER_RE.fullmatch(user):
        raise MeshError(f"usuário inválido: {user!r}")
    return Endpoint(host, port, user, parse_public_key(host_key))


def nearby(host: object) -> bool:
    """IPv4 da rede da casa ou da VPN. Nome, internet e o próprio aparelho não valem."""
    try:
        found = ipaddress.IPv4Address(host if isinstance(host, str) else "")
    except ValueError:
        return False
    odd = found.is_loopback or found.is_unspecified or found.is_multicast or found.is_reserved
    return (found.is_private or found in VPN) and not odd


def _check_peer(peer_id: str, peer: Any) -> None:
    """Levanta MeshError se faltar ou estiver estragado um campo que o resto do mesh usa."""
    ok = (
        NODE_ID_RE.fullmatch(peer_id)
        and isinstance(peer, dict)
        and peer.get("state") in TRUST_STATES
        and all(isinstance(peer.get(field), str) for field in ("key", "name", "fingerprint"))
    )
    if not ok:
        raise MeshError("campo ausente ou com formato inválido")
    parse_public_key(peer["key"])
    revoked = peer.get("revoked_keys", [])
    if not isinstance(revoked, list) or not all(isinstance(line, str) for line in revoked):
        raise MeshError("revoked_keys com formato inválido")
    if not isinstance(peer.get("calls_only", False), bool):
        raise MeshError("calls_only com formato inválido")
    port = peer.get("panel_port", 1024)
    if type(port) is not int or not 1024 <= port <= 65535:
        raise MeshError("panel_port com formato inválido")
    if "via" in peer and not (isinstance(peer["via"], str) and NODE_ID_RE.fullmatch(peer["via"])):
        raise MeshError("via com formato inválido")
    if "endpoint" not in peer:
        return
    where = peer["endpoint"]
    texts = isinstance(where, dict) and all(
        isinstance(where.get(field), str) for field in ("host", "user", "host_key")
    )
    if not texts or not isinstance(where.get("port"), int):
        raise MeshError("endereço com formato inválido")
    make_endpoint(where["host"], where["port"], where["user"], where["host_key"])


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
        try:
            _check_peer(peer_id, peer)
        except MeshError as exc:
            detail = f"par {peer_id!r} inválido: {exc}"
            raise StoreError(files.peers, "lista de pares", detail) from exc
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
    revoked_key: str | None = None  # id do par revogado que já usou esta chave


def plan_pair(
    paths: Paths,
    peer_id: str,
    name: str,
    key_text: str,
    fingerprint: str,
    endpoint: Endpoint | None = None,
) -> PairPlan:
    """Valida tudo antes de gravar. A impressão digital digitada bate com a da chave (M1)."""
    if not NODE_ID_RE.fullmatch(peer_id):
        raise MeshError(f"id de nó inválido: {peer_id!r} (16 caracteres hexadecimais)")
    if not NAME_RE.fullmatch(name):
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
    _refuse_shared(peers, peer_id, key)
    _refuse_loose(paths.home, key)
    previous = peers.get(peer_id, {}).get("state")
    return PairPlan(peer_id, name, key, endpoint, previous, _revoked_with(peers, key))


def _refuse_shared(peers: Mapping[str, Mapping[str, Any]], peer_id: str, key: PublicKey) -> None:
    """Chave em dois pares: revogar um deixaria o outro valendo."""
    for other_id, other in peers.items():
        if other_id != peer_id and other["key"] == key.line and other["state"] == "AUTHORIZED":
            raise MeshError(f"essa chave já pertence ao par {other_id} ({other['name']})")


def _revoked_with(peers: Mapping[str, Mapping[str, Any]], key: PublicKey) -> str | None:
    """Quem escolhe o node_id é o próprio par: o que identifica um revogado é a chave."""
    for peer_id in sorted(peers):
        peer = peers[peer_id]
        if key.line in peer.get("revoked_keys", []):
            return peer_id
        if peer["state"] == "REVOKED" and peer["key"] == key.line:
            return peer_id
    return None


def loose_keys(home: Path, key: PublicKey) -> list[str]:
    """Onde a chave aparece fora do bloco do ryx: lá ela não tem `command=` e dá shell livre."""
    found = []
    for name in ("authorized_keys", "authorized_keys2"):  # o sshd lê os dois por padrão
        try:
            lines = (home / ".ssh" / name).read_bytes().splitlines()
        except FileNotFoundError:
            continue
        marks = [line.strip() for line in lines if line.strip() in (START.encode(), END.encode())]
        whole = marks == [START.encode(), END.encode()]  # bloco quebrado não esconde nada
        inside_block = False
        for number, line in enumerate(lines, start=1):
            if line.strip() in (START.encode(), END.encode()):
                inside_block = whole and line.strip() == START.encode()
            elif not inside_block and not line.lstrip().startswith(b"#") and _has_key(line, key):
                found.append(f"{name}, linha {number}")
    return found


def _has_key(line: bytes, key: PublicKey) -> bool:
    for match in KEY_IN_LINE_RE.finditer(line):
        with suppress(binascii.Error):
            if base64.b64decode(match[1]) == key.blob:
                return True
    return False


def _refuse_loose(home: Path, key: PublicKey) -> None:
    where = loose_keys(home, key)
    if where:
        raise MeshError(
            f"essa chave já está fora do bloco do ryx ({'; '.join(where)}) e lá dá shell livre. "
            "Tire a linha à mão e pareie de novo."
        )


def forced_command(
    env: Mapping[str, str] | None = None,
    python: str | None = None,
    env_bin: str | None = None,
) -> str:
    """Comando que o sshd roda para o par. Só caminhos sem espaço, aspas ou `$` entram na linha.

    O sshd não repassa o ambiente de quem pareou; RYX_HOME e PYTHONPATH vão fixos na linha, e o
    relativo (`PYTHONPATH=src`) vira absoluto, porque o sshd roda o comando em outra pasta.
    """
    env = os.environ if env is None else env
    python = python or sys.executable
    if not SAFE_PATH_RE.fullmatch(python):
        raise MeshError(
            f"caminho do python com caractere não aceito no authorized_keys: {python!r}"
        )
    prefix = []
    for name in FORWARDED_ENV:
        value = env.get(name)
        if value:
            parts = [os.path.join(os.getcwd(), part) if part else "" for part in value.split(":")]
            if not all(SAFE_PATH_RE.fullmatch(part) for part in parts):
                raise MeshError(f"{name} com caractere não aceito no authorized_keys: {value!r}")
            prefix.append(f"{name}={':'.join(parts)}")
    head: list[str] = []
    if prefix:
        env_bin = env_bin or shutil.which("env") or ""
        if not SAFE_PATH_RE.fullmatch(env_bin):
            raise MeshError("comando env não encontrado num caminho aceito")
        head = [env_bin, *prefix]
    return " ".join([*head, python, "-P", "-m", "ryx", "node", "rpc"])


def authorized_line(
    peer_id: str, key: PublicKey, command: str, panel_port: int | None = None
) -> str:
    """A linha diz ao RPC qual chave entrou; o stderr não volta para o par (B1 e B3 da revisão).

    Com `panel_port`, o par também alcança essa porta deste aparelho, e nenhuma outra (ADR-0034). O
    sshd liga os dois sentidos juntos; escutar aqui fica preso à porta 1, que ninguém abre sem root.
    """
    forced = f"{command} --peer {peer_id} --key {key.fingerprint} 2>/dev/null"
    reach = ""
    if panel_port is not None:
        only = f'permitopen="127.0.0.1:{int(panel_port)}",permitlisten="127.0.0.1:1"'
        reach = f"port-forwarding,{only},"
    return f'restrict,{reach}command="{forced}" {key.line} {host_alias(peer_id)}'


def receives(peer: Mapping[str, Any]) -> bool:
    """O par pode entrar aqui? Não, se foi pareado só para ser chamado (`--call-only`)."""
    return peer["state"] == "AUTHORIZED" and not peer.get("calls_only", False)


def host_alias(peer_id: str) -> str:
    """Nome do par no known_hosts: cada par só vale pela própria chave, mesmo em IP repetido."""
    return f"ryx-peer-{peer_id}"


def render_block(peers: Mapping[str, Mapping[str, Any]], command: str) -> str:
    lines = [START, "# Gerenciado pelo ryx (ryx node pair/revoke); não edite dentro do bloco."]
    for peer_id in sorted(peers):
        peer = peers[peer_id]
        if receives(peer):
            key = parse_public_key(peer["key"])
            lines.append(authorized_line(peer_id, key, command, peer.get("panel_port")))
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


def _plan_authorized_keys(home: Path, block: str | None) -> tuple[bytes, bytes]:
    """(conteúdo atual, conteúdo novo): só o bloco do ryx muda. Recusa link simbólico."""
    target = authorized_keys_path(home)
    for path in (home / ".ssh", target):
        if path.is_symlink():
            raise MeshError(f"{path} é link simbólico: o ryx não grava através dele")
    old = target.read_bytes() if target.exists() else b""
    # surrogateescape: comentário em latin-1 volta para o disco com os mesmos bytes.
    text = old.decode("utf-8", "surrogateescape")
    return old, _replace_block(text, block).encode("utf-8", "surrogateescape")


def _write_authorized_keys(paths: Paths, home: Path, old: bytes, new: bytes) -> Path | None:
    """Guarda cópia do anterior e grava, com modo 0600. Sem mudança, não faz nada."""
    if new == old:
        return None
    target = authorized_keys_path(home)
    if not target.parent.exists():
        target.parent.mkdir(mode=0o700)
    backup = None
    if old:
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        backup = mesh_files(paths).root / f"authorized_keys.{stamp}.bak"
        _save_private(backup, old)
    _save_private(target, new)
    return backup


def save_text_private(path: Path, text: str) -> None:
    _save_private(path, text.encode("utf-8"))


def _save_private(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.ryx-tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            flush_to_disk(handle)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    flush_folder(path.parent)


def _known_hosts_text(peers: Mapping[str, Mapping[str, Any]]) -> str:
    lines = [
        f"{host_alias(peer_id)} {peers[peer_id]['endpoint']['host_key']}"
        for peer_id in sorted(peers)
        if peers[peer_id]["state"] == "AUTHORIZED"
        and isinstance(peers[peer_id].get("endpoint"), dict)
    ]
    return "\n".join(lines) + ("\n" if lines else "")


def _renew_known_hosts(paths: Paths, peer_id: str) -> None:
    """Refaz o known_hosts gravado por endereço (formato antigo) a partir do peers.json.

    Só quando falta a linha do par. Chave diferente da fixada continua recusada pelo ssh.
    """
    files = mesh_files(paths)
    prefix = f"{host_alias(peer_id)} "
    with suppress(FileNotFoundError):
        text = files.known_hosts.read_text(encoding="utf-8", errors="replace")
        if any(line.startswith(prefix) for line in text.splitlines()):
            return
    # Se não der agora, o ssh recusa por não conhecer o par e a próxima chamada tenta de novo.
    with suppress(MeshBusy, OSError), locked(files):
        save_text_private(files.known_hosts, _known_hosts_text(load_peers(paths)))


def _sync(
    paths: Paths,
    home: Path,
    peers: dict[str, dict[str, Any]],
    command: str | None,
    peers_first: bool,
) -> Path | None:
    """Grava pares, known_hosts e o bloco. Corte no meio sempre deixa o lado sem acesso.

    Na revogação, os pares vão primeiro: o RPC já recusa. No pareamento, vão por último: linha
    sem par no registro não vale nada. Sem `command`, ele é montado só se sobrar par autorizado.
    """
    if peers_first:
        save_peers(paths, peers)
    block = (
        render_block(peers, command or forced_command())
        if any(receives(peer) for peer in peers.values())
        else None
    )
    old, new = _plan_authorized_keys(home, block)
    save_text_private(mesh_files(paths).known_hosts, _known_hosts_text(peers))
    backup = _write_authorized_keys(paths, home, old, new)
    if not peers_first:
        save_peers(paths, peers)
    return backup


def apply_pair(
    paths: Paths,
    home: Path,
    plan: PairPlan,
    command: str | None,
    now: Clock = time.time,
    accept_revoked: bool = False,
    calls_only: bool = False,
    via: str | None = None,
) -> Path | None:
    """Grava o par e reescreve o bloco. Devolve a cópia do authorized_keys anterior, se houve.

    Com `calls_only`, só este nó chama: o par não ganha linha no authorized_keys e o RPC o recusa.

    Chave de par revogado só volta com `accept_revoked`, que é uma confirmação à parte. `via` é o
    par que trouxe este: revogar aquele leva este junto.
    """
    files = mesh_files(paths)
    with locked(files):
        peers = load_peers(paths)
        _refuse_shared(peers, plan.peer_id, plan.key)  # outro processo pode ter pareado agora
        revoked = _revoked_with(peers, plan.key)
        if revoked is not None and not accept_revoked:
            raise MeshError(
                f"essa chave é do par revogado {revoked}. Se quer mesmo devolver o acesso, "
                "acrescente --accept-revoked-key"
            )
        _refuse_loose(home, plan.key)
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
        if calls_only:
            if plan.endpoint is None:
                raise MeshError("par só para chamar precisa de endereço: --host, --user e a chave")
            record["calls_only"] = True
        if via is not None:
            record["via"] = via
        # Id revogado que volta com chave nova: a chave velha continua lembrada como revogada.
        before = peers.get(plan.peer_id, {})
        revoked_keys = [*before.get("revoked_keys", [])]
        if before.get("state") == "REVOKED":
            revoked_keys.append(before["key"])
        revoked_keys = [line for line in dict.fromkeys(revoked_keys) if line != plan.key.line]
        if revoked_keys:
            record["revoked_keys"] = revoked_keys
        peers[plan.peer_id] = record
        return _sync(paths, home, peers, command, peers_first=False)


def _cut(peer: dict[str, Any], now: Clock) -> None:
    peer["state"] = "REVOKED"
    peer["revoked_at"] = _now_iso(now)
    for field in ("endpoint", "grants", "panel_port"):
        peer.pop(field, None)


def revoke(
    paths: Paths, home: Path, peer_id: str, command: str | None = None, now: Clock = time.time
) -> Path | None:
    """Corta o acesso primeiro: ambiente ou arquivo ruim não pode impedir a revogação."""
    files = mesh_files(paths)
    with locked(files):
        peers = load_peers(paths)
        peer = peers.get(peer_id)
        if peer is None:
            raise MeshError(f"par desconhecido: {peer_id}")
        repeated = peer["state"] == "REVOKED"
        if not repeated:
            _cut(peer, now)
        for other in peers.values():  # quem ele trouxe sai com ele
            if other.get("via") == peer_id and other["state"] == "AUTHORIZED":
                _cut(other, now)
        # Revogação cortada no meio deixa a linha do par: repetir o comando termina o serviço.
        try:
            backup = _sync(paths, home, peers, command, peers_first=True)
        except MeshError as exc:
            raise MeshError(
                f"o par {peer_id} já é recusado neste nó, mas a linha dele pode ter ficado no "
                f"authorized_keys: {exc}. Corrija e repita o comando"
            ) from exc
        if repeated and backup is None:
            raise AlreadyRevoked(f"par já revogado: {peer_id}")
        return backup


def reach_panel(
    paths: Paths, home: Path, peer_id: str, port: int | None, command: str | None = None
) -> None:
    """Abre ou fecha, na linha deste par, o caminho até a porta do painel."""
    with locked(mesh_files(paths)):
        peers = load_peers(paths)
        peer = peers.get(peer_id)
        if port is not None and (peer is None or not receives(peer)):
            raise MeshError(f"par não autorizado: {peer_id}")
        if peer is None or peer.get("panel_port") == port:
            return
        if port is None:
            del peer["panel_port"]
        else:
            peer["panel_port"] = port
        _check_peer(peer_id, peer)
        _sync(paths, home, peers, command, peers_first=port is None)


def move(paths: Paths, peer_id: str, host: object, port: object) -> None:
    """O próprio par diz onde está agora. A chave do sshd dele continua a fixada no pareamento."""
    if not nearby(host) or type(port) is not int:
        raise MeshError("endereço novo não aceito: precisa ser da sua rede")
    files = mesh_files(paths)
    with locked(files):
        peers = load_peers(paths)
        peer = peers.get(peer_id, {})
        where = peer.get("endpoint")
        if peer.get("state") != "AUTHORIZED" or not isinstance(where, dict):
            raise MeshError("este par não tem endereço para trocar")
        make_endpoint(str(host), port, where["user"], where["host_key"])
        if (where["host"], where["port"]) != (host, port):
            where["host"], where["port"] = host, port
            save_peers(paths, peers)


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
        raise MeshError(f"versão de protocolo não suportada: {printable(repr(message['v']))}")
    if not isinstance(message["id"], str) or not NONCE_RE.fullmatch(message["id"]):
        raise MeshError("id da mensagem inválido (32 caracteres hexadecimais)")
    ts = message["ts"]
    if isinstance(ts, bool) or not isinstance(ts, int):
        raise MeshError("ts precisa ser inteiro (segundos desde 1970)")
    if not 0 <= ts < MAX_TS or abs(now - ts) > CLOCK_SKEW_S:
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
    if not isinstance(seen, dict) or not all(
        isinstance(v, dict) and all(isinstance(ts, int) for ts in v.values()) for v in seen.values()
    ):
        raise StoreError(files.nonces, what, "formato desconhecido")
    mine = {n: ts for n, ts in seen.get(peer_id, {}).items() if ts >= now - NONCE_TTL_S}
    if nonce in mine:
        raise MeshError("mensagem repetida (replay): id já usado")
    mine[nonce] = int(now)
    seen[peer_id] = mine
    save_state(files.nonces, seen)


@contextmanager
def rpc_slot(paths: Paths, peer_id: str) -> Iterator[None]:
    """Uma das vagas do par. São travas do kernel: processo morto solta a dele."""
    peer = load_peers(paths).get(peer_id)
    if peer is None or peer["state"] != "AUTHORIZED":
        raise MeshError("par não autorizado")
    if not KERNEL_LOCK:  # sem flock, a vaga de um processo morto ficaria presa
        yield
        return
    root = mesh_files(paths).root
    with ExitStack() as held:
        for number in range(MAX_RPC_PER_PEER):
            with suppress(LockBusy):
                held.enter_context(exclusive(root / f"rpc-{peer_id}-{number}.lock"))
                break
        else:
            raise MeshBusy(f"par com {MAX_RPC_PER_PEER} conexões abertas neste nó")
        yield


def read_message(stream: IO[bytes], timeout: float = READ_TIMEOUT_S) -> bytes:
    """Lê até o fim, até o tamanho máximo ou até o prazo, que vale para a mensagem inteira."""
    if os.name != "posix":  # no Windows o select não aceita pipe
        return stream.read(MAX_MESSAGE_BYTES + 1)
    fd, data, deadline = stream.fileno(), b"", time.monotonic() + timeout
    while len(data) <= MAX_MESSAGE_BYTES:
        ready, _, _ = select.select([fd], [], [], max(0.0, deadline - time.monotonic()))
        if not ready:
            raise MeshError(f"a mensagem não chegou inteira em {timeout:.0f} s")
        chunk = os.read(fd, MAX_MESSAGE_BYTES + 1 - len(data))
        if not chunk:
            break
        data += chunk
    return data


def refusal(exc: BaseException, nonce: object = None) -> dict[str, Any]:
    """Resposta de recusa. O par só vê o motivo quando ele foi escrito para isso."""
    if isinstance(exc, StoreError):  # o par não vê o caminho; pode repetir depois do conserto
        return _reply(nonce, False, f"{exc.what} ilegível neste nó", retry=True)
    if isinstance(exc, MeshError):
        return _reply(nonce, False, str(exc), retry=isinstance(exc, MeshBusy))
    if isinstance(exc, OSError):  # disco cheio, sem permissão
        why = exc.strerror or "desconhecido"
        return _reply(nonce, False, f"erro de disco neste nó: {why}", retry=True)
    return _reply(nonce, False, "erro interno neste nó", retry=True)


def handle_rpc(
    paths: Paths,
    peer_id: str,
    raw: bytes,
    version: str,
    now: Clock = time.time,
    handlers: Mapping[str, Handler] | None = None,
    key: str | None = None,
    on_error: Callable[[Exception], None] | None = None,
) -> dict[str, Any]:
    """Processa uma mensagem de um par. Nunca levanta exceção: erro vira resposta com ok=false.

    `key` é a impressão digital da chave que abriu a conexão, dita pelo comando forçado; `None` é só
    para quem chama dentro do próprio processo. `on_error` recebe a exceção, para o log local.
    """
    files = mesh_files(paths)
    nonce: object = None
    try:
        identity = load_identity(paths)
        if identity is None:
            raise MeshError("este nó não tem identidade")
        peer = load_peers(paths).get(peer_id)
        if peer is None or not receives(peer):
            raise MeshError("par não autorizado")
        if key is not None and key != parse_public_key(peer["key"]).fingerprint:
            raise MeshError(
                "a chave desta conexão não é a do registro: no nó que recebe, pareie de novo"
            )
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
    except Exception as exc:
        if on_error is not None:
            on_error(exc)
        return refusal(exc, nonce)


# ---------------------------------------------------------------- cliente


def new_message(
    kind: str, now: Clock = time.time, body: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    if kind not in MESSAGE_TYPES:
        raise MeshError(f"tipo de mensagem não permitido: {kind!r}")
    message = {"v": MESH_VERSION, "id": secrets.token_hex(16), "ts": int(now()), "type": kind}
    return message if body is None else {**message, "body": dict(body)}


def _ssh_path(path: Path) -> str:
    """Caminho para `-o`: sem aspas o ssh o parte no espaço, e `%x` ele troca por outra coisa."""
    if os.name == "nt":
        # O ssh do Git para Windows perde aspas sem espaço em volta; barra normal vale em todos.
        return path.as_posix().replace("%", "%%").replace(" ", "\\ ")
    text = str(path).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def ssh_argv(paths: Paths, endpoint: Mapping[str, Any], peer_id: str) -> list[str]:
    """Sem config do usuário (-F /dev/null), só a chave do ryx, host key fixada no pareamento."""
    files = mesh_files(paths)
    return [
        "ssh",
        "-T",
        "-F",
        "none" if os.name == "nt" else os.devnull,  # `nul` não abre no ssh do Git
        "-o",
        f"IdentityFile={_ssh_path(files.key)}",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={_ssh_path(files.known_hosts)}",
        "-o",
        f"HostKeyAlias={host_alias(peer_id)}",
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


def tunnel_argv(
    paths: Paths, endpoint: Mapping[str, Any], peer_id: str, here: int, there: int
) -> list[str]:
    """O mesmo ssh, sem comando nenhum: só leva a porta `here` deste aparelho à `there` do par."""
    argv = ssh_argv(paths, endpoint, peer_id)[:-1]
    at = argv.index("--")
    extra = ["-N", "-L", f"127.0.0.1:{here}:127.0.0.1:{there}"]
    for option in ("ExitOnForwardFailure=yes", "ServerAliveInterval=10", "ServerAliveCountMax=3"):
        extra += ["-o", option]
    return [*argv[:at], *extra, *argv[at:]]


def _text(raw: bytes | str | None) -> str:
    return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw or ""


def _parse_reply(raw: bytes | str | None) -> dict[str, Any] | None:
    """O único lugar que interpreta o que o par mandou. O que não for do protocolo vira None."""
    data = raw.encode("utf-8", "replace") if isinstance(raw, str) else raw or b""
    if len(data) > MAX_MESSAGE_BYTES:
        raise LinkError("resposta grande demais")
    try:
        reply = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):  # ValueError cobre UTF-8, JSON e número gigante
        return None
    return reply if isinstance(reply, dict) and _shallow(reply) else None


def _shallow(value: object) -> bool:
    level = [value]
    for _ in range(MAX_REPLY_DEPTH):
        level = [
            child
            for item in level
            if isinstance(item, (dict, list))
            for child in (item.values() if isinstance(item, dict) else item)
        ]
        if not level:
            return True
    return False


def call(
    paths: Paths,
    peer_id: str,
    kind: str,
    runner: Runner = _exchange,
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
        raise SetupError("este nó não tem identidade: rode ryx node init --apply")
    _renew_known_hosts(paths, peer_id)
    message = new_message(kind, now, body)
    argv = ssh_argv(paths, endpoint, peer_id)
    try:
        done = runner(argv, input=json.dumps(message), timeout=CALL_TIMEOUT_S)
    except FileNotFoundError as exc:
        raise SetupError("ssh não encontrado (no Termux: pkg install openssh)") from exc
    except subprocess.TimeoutExpired as exc:
        raise LinkError(f"par {peer_id} não respondeu em {CALL_TIMEOUT_S}s") from exc
    reply = _parse_reply(done.stdout)
    if reply is None:
        lines = _text(done.stderr).strip().splitlines()
        detail = printable(lines[-1]) if lines else done.returncode
        raise LinkError(f"sem resposta válida do par (ssh: {detail})")
    if reply.get("id") is None and reply.get("ok") is False:
        raise RefusedError(f"o par recusou a mensagem: {printable(reply.get('error'))}")
    if reply.get("id") != message["id"] or reply.get("v") != MESH_VERSION:
        raise LinkError("resposta não corresponde à mensagem enviada")
    if not isinstance(reply.get("ok"), bool):
        raise LinkError("resposta sem campo ok")
    return reply


def farewell(paths: Paths, peer_id: str, runner: Runner = _exchange) -> Callable[[], bool]:
    """Prepara o aviso de saída. Quem chama corta o acesso primeiro e só depois avisa."""
    peer = load_peers(paths).get(peer_id, {})
    where = peer.get("endpoint") if peer.get("state") == "AUTHORIZED" else None
    if not isinstance(where, dict) or load_identity(paths) is None:
        return lambda: False
    endpoint = dict(where)

    def tell() -> bool:
        message = new_message("leave")
        with tempfile.TemporaryDirectory(prefix="ryx-", ignore_cleanup_errors=True) as folder:
            # A revogação já tirou o par do known_hosts: a chave dele vai à parte, só para isto.
            known = Path(folder) / "known_hosts"
            save_text_private(known, f"{host_alias(peer_id)} {endpoint['host_key']}\n")
            name = "UserKnownHostsFile="
            argv = [
                f"{name}{_ssh_path(known)}" if arg.startswith(name) else arg
                for arg in ssh_argv(paths, endpoint, peer_id)
            ]
            try:
                done = runner(argv, input=json.dumps(message), timeout=CALL_TIMEOUT_S)
                reply = _parse_reply(done.stdout)
            except (OSError, subprocess.TimeoutExpired, MeshError):
                return False
        return bool(reply and reply.get("id") == message["id"] and reply.get("ok") is True)

    return tell
