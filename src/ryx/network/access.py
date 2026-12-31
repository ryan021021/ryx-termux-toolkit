"""O bloco do ryx no `authorized_keys` e o `known_hosts` dos pares (ADR-0004).

Uma linha por par, com `restrict,command="… node rpc --peer ID"`: o par nunca escolhe o comando
(M4).
"""

from __future__ import annotations

import base64
import binascii
import os
import re
import shutil
import sys
from collections.abc import Mapping
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ryx.core.paths import Paths, mesh_files
from ryx.core.state import flush_folder, flush_to_disk
from ryx.network.errors import MeshError
from ryx.network.identity import PublicKey, parse_public_key
from ryx.network.meshstore import save_peers

START = "# >>> ryx mesh >>>"
END = "# <<< ryx mesh <<<"
KEY_IN_LINE_RE = re.compile(rb"ssh-ed25519[ \t]+([A-Za-z0-9+/=]+)")
SAFE_PATH_RE = re.compile(r"^/[A-Za-z0-9/._+-]+$")
# Variáveis que o comando forçado repassa (o sshd não herda o ambiente de quem pareou).
FORWARDED_ENV = ("RYX_HOME", "PYTHONPATH")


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


def known_hosts_text(peers: Mapping[str, Mapping[str, Any]]) -> str:
    lines = [
        f"{host_alias(peer_id)} {peers[peer_id]['endpoint']['host_key']}"
        for peer_id in sorted(peers)
        if peers[peer_id]["state"] == "AUTHORIZED"
        and isinstance(peers[peer_id].get("endpoint"), dict)
    ]
    return "\n".join(lines) + ("\n" if lines else "")


def sync(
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
    save_text_private(mesh_files(paths).known_hosts, known_hosts_text(peers))
    backup = _write_authorized_keys(paths, home, old, new)
    if not peers_first:
        save_peers(paths, peers)
    return backup
