"""Falar com um par: monta o `ssh`, manda a mensagem e lê a resposta com limite de tempo e bytes."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import IO, Any

from ryx.core.paths import Paths, mesh_files
from ryx.core.text import printable
from ryx.network import access, pairing, wire
from ryx.network.errors import LinkError, MeshBusy, MeshError, RefusedError, SetupError
from ryx.network.identity import QUIET, load_identity
from ryx.network.meshstore import MESH_VERSION, Clock, Runner, locked
from ryx.network.wire import MAX_MESSAGE_BYTES

CALL_TIMEOUT_S = 30
MAX_STDERR_BYTES = 16 * 1024
MAX_REPLY_DEPTH = 8  # a resposta mais funda do protocolo tem 4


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


def _renew_known_hosts(paths: Paths, peer_id: str) -> None:
    """Refaz o known_hosts gravado por endereço (formato antigo) a partir do peers.json.

    Só quando falta a linha do par. Chave diferente da fixada continua recusada pelo ssh.
    """
    files = mesh_files(paths)
    prefix = f"{access.host_alias(peer_id)} "
    with suppress(FileNotFoundError):
        text = files.known_hosts.read_text(encoding="utf-8", errors="replace")
        if any(line.startswith(prefix) for line in text.splitlines()):
            return
    # Se não der agora, o ssh recusa por não conhecer o par e a próxima chamada tenta de novo.
    with suppress(MeshBusy, OSError), locked(files):
        access.save_text_private(
            files.known_hosts, access.known_hosts_text(pairing.load_peers(paths))
        )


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
        f"HostKeyAlias={access.host_alias(peer_id)}",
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
    peer = pairing.load_peers(paths).get(peer_id)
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
    message = wire.new_message(kind, now, body)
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
    peer = pairing.load_peers(paths).get(peer_id, {})
    where = peer.get("endpoint") if peer.get("state") == "AUTHORIZED" else None
    if not isinstance(where, dict) or load_identity(paths) is None:
        return lambda: False
    endpoint = dict(where)

    def tell() -> bool:
        message = wire.new_message("leave")
        with tempfile.TemporaryDirectory(prefix="ryx-", ignore_cleanup_errors=True) as folder:
            # A revogação já tirou o par do known_hosts: a chave dele vai à parte, só para isto.
            known = Path(folder) / "known_hosts"
            access.save_text_private(
                known, f"{access.host_alias(peer_id)} {endpoint['host_key']}\n"
            )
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
