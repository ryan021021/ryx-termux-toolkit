"""O computador abre o painel de um celular da rede (ADR-0034). Aqui não roda servidor nenhum.

O `ssh` leva uma porta deste computador até a do painel, com a chave fixada quando os dois se
juntaram. O celular decide: sem a permissão `painel`, dada na tela dele, nada disto abre.
"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess  # noqa: S404
import threading
import time
import webbrowser
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ryx.core.paths import Paths
from ryx.core.text import printable
from ryx.network import mesh_tasks, pairing, ssh
from ryx.network.errors import MeshError
from ryx.network.identity import QUIET

HOST = "127.0.0.1"
OPEN_S = 15.0
RETRY_S = 3.0
SHORT_S = 5.0  # janela que fecha antes disso só passou o endereço para outra já aberta
TOKEN_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
BROWSERS = ("msedge", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
WINDOWS_BROWSERS = (
    "Microsoft/Edge/Application/msedge.exe",
    "Google/Chrome/Application/chrome.exe",
    "BraveSoftware/Brave-Browser/Application/brave.exe",
)


def phones(paths: Paths) -> dict[str, dict[str, Any]]:
    """Os aparelhos que este computador sabe chamar."""
    return {
        key: peer
        for key, peer in sorted(pairing.load_peers(paths).items())
        if peer["state"] == "AUTHORIZED" and "endpoint" in peer
    }


def pick(paths: Paths, wanted: str | None) -> str:
    """O aparelho pelo nome ou pelo id; sem nenhum dos dois, o único que houver."""
    found = phones(paths)
    if wanted is None:
        if len(found) == 1:
            return next(iter(found))
        many = "diga qual: " + ", ".join(peer["name"] for peer in found.values())
        raise MeshError(many if found else "nenhum celular ainda; junte um com: ryx node enter")
    named = [key for key, peer in found.items() if wanted in (key, peer["name"])]
    if len(named) != 1:
        raise MeshError(f"não conheço este celular: {printable(wanted, 60)}")
    return named[0]


def free_port() -> int:
    """Livre e alta: o sorteio do Windows cai em portas baixas, e várias o navegador bloqueia."""
    for _ in range(50):
        port = 20000 + secrets.randbelow(12000)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((HOST, port))
            except OSError:
                continue
            return port
    raise MeshError("não achei porta livre neste computador")


def _answers(port: int) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=0.5):
            return True
    except OSError:
        return False


class Tunnel:
    """O caminho até um celular. Se o Wi-Fi cair, ele refaz pela mesma porta até `close`."""

    def __init__(
        self,
        paths: Paths,
        peer_id: str,
        call: mesh_tasks.Caller = mesh_tasks.contact,
        start: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        self.paths, self.peer_id = paths, peer_id
        self._call, self._start = call, start
        self._process: Any = None
        self._lock = threading.Lock()
        self._over = threading.Event()
        self.port = free_port()
        self._there = 0

    def _ask(self) -> str:
        reply = self._call(self.paths, self.peer_id, "panel", {"port": self.port})
        if not reply.get("ok"):
            error = printable(str(reply.get("error")), 200)
            if "não liberado" in error:
                error = (
                    "falta a permissão: no celular, toque em Rede e ligue “abrir o painel daqui”"
                )
            raise MeshError(error)
        result = reply.get("result")
        found = result if isinstance(result, Mapping) else {}
        port, token = found.get("port"), found.get("token")
        good = type(port) is int and 1024 <= port <= 65535 and isinstance(token, str)
        if not good or not 20 <= len(token) <= 100 or not TOKEN_CHARS.issuperset(token):
            raise MeshError("o celular respondeu algo que não entendi; atualize o Kraken nele")
        self._there = port
        return token

    def _dig(self) -> None:
        peer = phones(self.paths).get(self.peer_id)
        if peer is None:
            raise MeshError("este celular saiu da rede")
        argv = ssh.tunnel_argv(self.paths, peer["endpoint"], self.peer_id, self.port, self._there)
        with self._lock:
            if self._over.is_set():
                return
            self._process = self._start(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=QUIET,
            )

    def open(self) -> str:
        """Endereço do painel, que vale uma vez e por um minuto."""
        first = self._process is None
        token = self._ask()
        if first:
            self._dig()
            end = time.monotonic() + OPEN_S
            while not _answers(self.port):
                if self._process.poll() is not None or time.monotonic() > end:
                    self.close()
                    raise MeshError("o SSH do celular não abriu o caminho; confira o Wi-Fi")
                time.sleep(0.1)
            threading.Thread(target=self._keep, daemon=True).start()
        return f"http://{HOST}:{self.port}/?token={token}"

    def _keep(self) -> None:
        while not self._over.is_set():
            try:
                self._process.wait()
                if self._over.wait(RETRY_S):
                    return
                self._dig()
            except (OSError, MeshError):
                if self._over.wait(RETRY_S):
                    return

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def close(self) -> None:
        self._over.set()
        with self._lock:
            process = self._process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


def browser(env: Mapping[str, str] | None = None) -> str | None:
    """Um navegador que abre janela sem barra. Sem ele, serve o padrão do sistema."""
    env = os.environ if env is None else env
    if os.name == "nt":
        for base in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
            for name in WINDOWS_BROWSERS:
                if env.get(base) and (found := Path(env[base]) / name).is_file():
                    return str(found)
        return None
    return next((path for name in BROWSERS if (path := shutil.which(name))), None)


def show(paths: Paths, peer_id: str, url: str, start: Callable[..., Any] = subprocess.Popen) -> Any:
    """Abre numa janela própria, com perfil só dela: extensão do navegador da pessoa não entra."""
    program = browser()
    if program is None:
        if not webbrowser.open(url):
            raise MeshError("não achei navegador neste computador")
        return None
    profile = paths.state_dir / "janela" / peer_id
    profile.mkdir(parents=True, exist_ok=True)
    flags = ["--no-first-run", "--no-default-browser-check", "--disable-background-mode"]
    return start(
        [program, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1280,860", *flags],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def visit(paths: Paths, peer_id: str, out: Callable[[str], object]) -> None:
    """Abre e segura o caminho até a janela fechar."""
    tunnel = Tunnel(paths, peer_id)
    try:
        url = tunnel.open()
        since = time.monotonic()
        window = show(paths, peer_id, url)
        out("painel aberto; fechar a janela fecha o caminho")
        if window is not None:
            window.wait()
        if window is None or time.monotonic() - since < SHORT_S:
            out("deixe este terminal aberto enquanto usa; Ctrl-C fecha o caminho")
            while True:
                time.sleep(1)
    finally:
        tunnel.close()
