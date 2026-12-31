"""Por que este nó não fala com um par: endereço, porta, chave do sshd e resposta do ryx.

Só leitura: não muda pares nem presença. Par revogado não recebe conexão nenhuma. O `ssh` do mesh
confere a chave de host por conta própria; aqui ela é lida antes só para explicar a falha.
"""

from __future__ import annotations

import ipaddress
import socket
import subprocess
from collections.abc import Callable
from typing import Any

from ryx.core.outcome import FAIL, OK, WARN, Check
from ryx.core.paths import Paths
from ryx.core.text import printable
from ryx.network import pairing, ssh
from ryx.network.errors import MeshError
from ryx.network.identity import load_identity, parse_public_key

PORT_TIMEOUT_S = 3.0
SCAN_TIMEOUT_S = 5
MAX_ADDRESSES = 4
CGNAT = ipaddress.ip_network("100.64.0.0/10")

Resolver = Callable[[str, int], list[str]]
Connector = Callable[[str, int], None]  # levanta OSError se não abrir
Scanner = Callable[[str, int], str | None]  # impressão digital da chave de host, ou None
Caller = Callable[..., dict[str, Any]]


def resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def connect(address: str, port: int) -> None:
    with socket.create_connection((address, port), timeout=PORT_TIMEOUT_S):
        pass


def scan(host: str, port: int) -> str | None:
    argv = ["ssh-keyscan", "-T", str(SCAN_TIMEOUT_S), "-p", str(port), "-t", "ed25519", host]
    try:
        done = subprocess.run(  # noqa: S603
            argv, capture_output=True, timeout=SCAN_TIMEOUT_S + 3, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in done.stdout.decode("utf-8", "replace").splitlines():
        fields = line.split()
        if len(fields) >= 3 and not line.startswith("#"):
            try:
                return parse_public_key(f"{fields[1]} {fields[2]}").fingerprint
            except MeshError:
                continue
    return None


def route(addresses: list[str]) -> str:
    """`local`, `cgnat` ou `public`."""
    parsed = [ipaddress.ip_address(address.split("%", 1)[0]) for address in addresses]
    if any(ip.version == 4 and ip in CGNAT for ip in parsed):
        return "cgnat"
    return "local" if all(ip.is_private or ip.is_link_local for ip in parsed) else "public"


_ROUTES = {
    "local": "rede local",
    "cgnat": "faixa 100.64.0.0/10: VPN, ou operadora que não aceita entrada",
    "public": "endereço público",
}
_CLOSED = {
    "local": "ligue o sshd do par (no Termux: sv up sshd), confira a porta e se os dois estão no "
    "mesmo Wi-Fi; rede de visitante costuma isolar os aparelhos",
    "cgnat": "se for VPN, ligue nos dois; se for a operadora, ponha os dois na mesma rede ou VPN",
    "public": "atrás de roteador a porta não abre de fora: use a mesma rede ou uma VPN",
}


def _open(addresses: list[str], port: int, connector: Connector) -> bool:
    for address in addresses[:MAX_ADDRESSES]:
        try:
            connector(address, port)
        except OSError:
            continue
        return True
    return False


def diagnose(
    paths: Paths,
    peer_id: str,
    resolver: Resolver = resolve,
    connector: Connector = connect,
    scanner: Scanner = scan,
    caller: Caller = ssh.call,
) -> list[Check]:
    """Um passo por vez, e para no primeiro que impede os seguintes."""
    peer = pairing.load_peers(paths).get(peer_id)
    if peer is None:
        raise MeshError(f"par desconhecido: {peer_id}")
    if peer["state"] != "AUTHORIZED":
        fix = "nenhuma conexão foi feita; para voltar, pareie de novo"
        return [Check("par", FAIL, f"{peer['name']} está {peer['state']}", fix)]
    checks = [Check("par", OK, f"{peer['name']} autorizado")]
    where = peer.get("endpoint")
    if where is None:
        fix = "normal se só ele chama este nó; senão, pareie com --host, --user e --host-key"
        return [*checks, Check("endereço", WARN, "o par não tem endereço guardado", fix)]
    if load_identity(paths) is None:
        fix = "ryx node init --apply"
        return [*checks, Check("identidade", FAIL, "este nó não tem identidade", fix)]

    host, port = where["host"], where["port"]
    try:
        addresses = resolver(host, port)
    except (OSError, UnicodeError):
        addresses = []
    if not addresses:
        fix = "confira o nome ou pareie de novo com o IP do par"
        return [*checks, Check("endereço", FAIL, f"{host} não foi encontrado na rede", fix)]
    kind = route(addresses)
    checks.append(
        Check("endereço", OK, f"{', '.join(addresses[:MAX_ADDRESSES])} ({_ROUTES[kind]})")
    )
    if not _open(addresses, port, connector):
        return [*checks, Check("porta", FAIL, f"{port} fechada ou sem resposta", _CLOSED[kind])]
    checks.append(Check("porta", OK, f"{port} aberta"))

    expected = parse_public_key(where["host_key"]).fingerprint
    found = scanner(host, port)
    if found is None:
        checks.append(Check("chave do sshd", WARN, "não consegui ler antes; o ssh confere sozinho"))
    elif found != expected:
        detail = f"DIFERENTE da pareada: veio {found}, esperava {expected}"
        fix = "aparelho trocado, Termux reinstalado ou intruso: confira na tela do par e repareie"
        return [*checks, Check("chave do sshd", FAIL, detail, fix)]
    else:
        checks.append(Check("chave do sshd", OK, "é a pareada"))
    try:
        reply = caller(paths, peer_id, "ping")
    except MeshError as exc:
        fix = "no par, confira se este nó está autorizado (ryx node list) e se o ryx abre"
        return [*checks, Check("ryx", FAIL, printable(exc), fix)]
    if not reply["ok"]:
        fix = "o motivo completo está no log do par"
        return [*checks, Check("ryx", FAIL, f"recusou: {printable(reply.get('error'))}", fix)]
    return [*checks, Check("ryx", OK, "respondeu")]
