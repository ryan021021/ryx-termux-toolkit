"""O aparelho por dentro: endereço, porta, carga, memória, usuário e chave do SSH."""

from __future__ import annotations

import functools
import os
import shutil
import socket
import struct
import time
from collections.abc import Callable
from pathlib import Path

from ryx.core.platform import run_text
from ryx.host import phones

CONNECT_TIMEOUT_S = 1.0


def port_open(port: int, connect: Callable[..., object] = socket.create_connection) -> bool:
    try:
        conn = connect(("127.0.0.1", port), timeout=CONNECT_TIMEOUT_S)
    except OSError:
        return False
    close = getattr(conn, "close", None)
    if close:
        close()
    return True


# Economia de bateria muda de nome por fabricante. É orientação, não medida.
@functools.lru_cache(maxsize=8)  # o fabricante não muda, e cada consulta abre um processo
def battery_tip(runner: Callable[[list[str]], str | None] = run_text) -> str:
    return phones.tip(runner(["getprop", "ro.product.manufacturer"]))


# O Android nega a lista de interfaces a um app, mas responde o endereço de um nome conhecido.
MOBILE = tuple(f"{kind}{n}" for kind in ("rmnet", "rmnet_data", "ccmni") for n in range(8))
LOCAL = ("wlan0", "wlan1", "swlan0", "ap0", "eth0", "rndis0")


def interface_address(name: str) -> str | None:
    try:
        import fcntl

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            asked = struct.pack("256s", name.encode("ascii"))
            return socket.inet_ntoa(fcntl.ioctl(sock, 0x8915, asked)[20:24])  # SIOCGIFADDR
    except (ImportError, OSError):
        return None


def network(ask: Callable[[str], str | None] = interface_address) -> tuple[str | None, bool]:
    """Endereço em que outro aparelho da rede entra, e se só há dados móveis.

    O endereço da operadora fica de fora: ela não deixa ninguém entrar por ele.
    """
    found = lan_address()
    if found is None or found not in map(ask, MOBILE):
        return found, False
    near = next(filter(None, map(ask, LOCAL)), None)  # roteando o Wi-Fi com os dados ligados
    return near, near is None


def lan_address() -> str | None:
    """IP da rota de saída. `connect` em UDP só escolhe a rota: nenhum pacote sai."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))  # endereço reservado para documentação
            found = sock.getsockname()[0]
    except OSError:
        return None
    return None if found.startswith(("127.", "0.")) else found


def login_name() -> str | None:
    try:
        import pwd

        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, AttributeError):
        return None


def uptime_s() -> int | None:
    """Desde que o aparelho ligou, contando o tempo dormindo. Funciona onde /proc é fechado."""
    clock = getattr(time, "CLOCK_BOOTTIME", None)
    return int(time.clock_gettime(clock)) if clock is not None else None


def load_percent(path: Path = Path("/proc/loadavg")) -> int | None:
    """Carga do último minuto sobre os núcleos. O Android novo nega a leitura: fica None."""
    try:
        load = float(path.read_text(encoding="ascii").split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return round(100 * load / (os.cpu_count() or 1))


def disk_total_mb(folder: Path) -> int | None:
    try:
        return shutil.disk_usage(folder).total // (1024 * 1024)
    except OSError:
        return None
