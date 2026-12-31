"""A loja: apps do repositório oficial do Termux, instalados pelo `pkg` do próprio Termux.

- A vitrine é fixa e mora em `catalogue.py`. Fora dela, vale qualquer
  pacote que o repositório configurado tenha.
- Antes de gravar, o próprio `apt-get` simula: a pessoa vê o que entra, o que atualiza e o que sai.
  Instalação que apagaria outro pacote é recusada, e pacote de que o servidor precisa não sai.
- App com página própria sobe só em 127.0.0.1, com o comando escrito na vitrine (ADR-0007).
- O Termux não isola um app do outro: o que for instalado enxerga o mesmo que o ryx.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import secrets
import shutil
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.platform import run_status
from ryx.core.state import save_state
from ryx.core.text import printable
from ryx.host import device
from ryx.shop import outside, store
from ryx.shop.catalogue import APPS, CATALOGUE, KITS, SECRET, App
from ryx.shop.catalogue import Kit as Kit  # quem usa a loja importa só a loja

PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9+.-]{0,63}")
QUERY_RE = re.compile(r"[\w][\w +.-]{0,59}")
LINE_RE = re.compile(r"(Inst|Remv) (\S+)(?: \[([^\]]*)\])?(?: \((\S+))?")
READ_TIMEOUT_S = 60.0
MAX_FOUND = 60
MAX_SAID = 12  # nomes por linha do plano

# Sem estes o celular deixa de ser servidor, ou o próprio ryx para de abrir.
PROTECTED = frozenset(
    "apt bash coreutils dash dpkg openssh python runit termux-am termux-exec termux-keyring "
    "termux-services termux-tools".split()
)

Status = Callable[..., "tuple[int, str] | None"]


def by_package(package: str) -> App | None:
    return next((app for app in APPS if app.package == package), None)


def by_service(name: str) -> App | None:
    return next((app for app in APPS if app.web and app.service == name), None)


def find(app_id: str) -> App:
    app = CATALOGUE.get(app_id)
    if app is None:
        raise UserError("esse app não está na loja; veja: ryx store list")
    return app


def package_name(raw: str) -> str:
    """App da vitrine pelo id, ou qualquer nome de pacote bem formado."""
    name = CATALOGUE[raw].package if raw in CATALOGUE else raw
    if not PACKAGE_RE.fullmatch(name):
        raise UserError("nome de pacote inválido: use letras minúsculas, números, +, . e -")
    return name


@dataclass(frozen=True)
class Change:
    """O que o apt faria: pacotes que entram, que atualizam e que saem."""

    adds: tuple[str, ...]
    updates: tuple[str, ...]
    drops: tuple[str, ...]
    versions: tuple[tuple[str, str, str], ...] = ()  # (pacote, de, para) do que atualiza

    def lines(self) -> list[str]:
        parts = (("entra", self.adds), ("atualiza", self.updates), ("sai", self.drops))
        return [
            f"  {word}: {', '.join(names[:MAX_SAID])}"
            + (f" e mais {len(names) - MAX_SAID}" if len(names) > MAX_SAID else "")
            for word, names in parts
            if names
        ]


def read_change(out: str) -> Change:
    adds, updates, drops, versions = [], [], [], []
    for line in out.splitlines():
        match = LINE_RE.match(line)
        if match:
            kind, name, old, new = match.groups()
            (drops if kind == "Remv" else updates if old is not None else adds).append(name)
            if kind == "Inst" and old is not None:
                versions.append((name, old, new or ""))
    return Change(tuple(adds), tuple(updates), tuple(drops), tuple(versions))


INFO = {"Version": "version", "Homepage": "site", "Depends": "depends", "Maintainer": "keeper",
        "Description": "about", "Installed-Size": "size", "Size": "download"}  # fmt: skip


def read_info(out: str) -> dict[str, object]:
    """A primeira ficha do `apt-cache show`: a versão que seria instalada."""
    found: dict[str, object] = {}
    for line in out.partition("\n\n")[0].splitlines():
        key, colon, value = line.partition(":")
        if colon and key in INFO:
            found[INFO[key]] = printable(value.strip(), 400)
    size, download = str(found.get("size", "")), str(found.get("download", ""))
    depends = [part.split()[0] for part in str(found.get("depends", "")).split(",") if part.strip()]
    site = str(found.get("site", ""))
    return {
        "version": found.get("version"),
        "about": found.get("about"),
        "keeper": found.get("keeper"),
        "site": site if site.startswith(("https://", "http://")) else None,
        "mb": max(1, int(size) // 1024) if size.isdecimal() else None,
        "download_mb": max(1, int(download) // 1024**2) if download.isdecimal() else None,
        "depends": depends[:40],
    }


class Store:
    def __init__(
        self, status: Status = run_status, which: Callable[[str], str | None] = shutil.which
    ) -> None:
        self._status, self._which = status, which

    def require(self) -> None:
        if self._which("pkg") is None or self._which("apt-get") is None:
            raise UserError("a loja só funciona no Termux, com o pkg")

    def _read(self, *command: str) -> tuple[int, str]:
        found = self._status(["env", "LC_ALL=C", *command], timeout=READ_TIMEOUT_S)
        if found is None:
            raise UserError(f"{command[0]} não respondeu; tente de novo daqui a pouco")
        return found

    def installed(self) -> set[str] | None:
        """Pacotes instalados; None fora de um sistema com dpkg ou se ele não responder."""
        if self._which("dpkg-query") is None:
            return None
        found = self._status(
            ["dpkg-query", "-W", "-f=${db:Status-Abbrev}|${Package}\n"], timeout=READ_TIMEOUT_S
        )
        if found is None or found[0] != 0:
            return None
        rows = (line.partition("|") for line in found[1].splitlines())
        return {name.strip() for state, _, name in rows if state.startswith("ii")}

    def info(self, package: str) -> dict[str, object]:
        """A ficha do pacote na lista que o aparelho já baixou."""
        if self._which("apt-cache") is None:
            raise UserError("a loja só funciona no Termux, com o pkg")
        code, out = self._read("apt-cache", "show", "--", package)
        if code != 0 or not out:
            raise UserError(f"{package} não está no repositório do Termux")
        return read_info(out)

    def weigh(self, found: Change) -> tuple[int, int] | None:
        """(baixa, ocupa) em bytes, com as dependências. None se o apt não souber dizer."""
        names = [*found.adds, *found.updates]
        if not names or self._which("apt-cache") is None:
            return None
        code, out = self._read("apt-cache", "show", "--no-all-versions", "--", *names)
        if code != 0:
            return None
        download = grows = 0
        seen = set()
        for sheet in out.split("\n\n"):
            rows = dict(line.split(": ", 1) for line in sheet.splitlines() if ": " in line)
            name, size = rows.get("Package", ""), rows.get("Size", "")
            if name not in names or name in seen or not size.isdecimal():
                continue
            seen.add(name)
            download += int(size)
            kept = rows.get("Installed-Size", "")
            if name in found.adds and kept.isdecimal():
                grows += int(kept) * 1024
        return (download, grows) if len(seen) == len(set(names)) else None

    def updates(self) -> Change:
        """O que uma atualização faria, com a lista que o aparelho já baixou."""
        self.require()
        code, out = self._read("apt-get", "-s", "-q", "dist-upgrade")
        if code != 0:
            raise UserError("o apt não conseguiu montar a atualização; confira com: pkg update")
        found = read_change(out)
        self._keep(found)
        return found

    @staticmethod
    def _keep(found: Change) -> None:
        locked = sorted(PROTECTED & set(found.drops))
        if locked:
            raise UserError(f"não tiro {', '.join(locked)}: o servidor depende disso")

    def change(self, verb: str, *packages: str) -> Change:
        """Pergunta ao apt, sem baixar nem gravar nada."""
        self.require()
        package = ", ".join(packages)
        code, out = self._read("apt-get", "-s", "-q", verb, *packages)
        if code != 0:
            raise UserError(
                f"o Termux não tem como fazer isso com {package}; confira o nome na busca, ou "
                "atualize a lista com: pkg update"
            )
        found = read_change(out)
        if verb == "install" and found.drops:
            raise UserError(
                f"instalar {package} apagaria {', '.join(found.drops[:5])}; não faço isso sozinho"
            )
        self._keep(found)
        return found

    def search(self, text: str) -> list[tuple[str, str]]:
        """(pacote, descrição) do repositório configurado no aparelho."""
        if not QUERY_RE.fullmatch(text):
            raise UserError("busque por letras, números, espaço, +, . ou -")
        if self._which("apt-cache") is None:
            raise UserError("a loja só funciona no Termux, com o pkg")
        words = [re.escape(word) for word in text.lower().split()]
        _code, out = self._read("apt-cache", "search", "--", *words)
        rows = [line.partition(" - ") for line in out.splitlines()]
        found = [(name, about) for name, _, about in rows if PACKAGE_RE.fullmatch(name)]
        wanted = text.lower().strip()
        found.sort(key=lambda row: (row[0] != wanted, wanted not in row[0], len(row[0]), row[0]))
        return found[:MAX_FOUND]


def data_dir(app: App, home: Path) -> Path:
    return home / "ryx-apps" / app.id


# ---- a porta de cada app neste aparelho ---------------------------------------------------------

SPARE = range(8700, 8800)  # quando a da vitrine já é de outro programa


def ports(paths: Paths) -> dict[str, int]:
    try:
        data = json.loads((paths.state_dir / "loja.json").read_text(encoding="utf-8"))
        saved = data["ports"].items()
    except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError):
        return {}
    return {key: port for key, port in saved if key in CATALOGUE and port in SPARE}


def keep_port(paths: Paths, app: App) -> None:
    saved = ports(paths)
    if app.web and app.web.port in SPARE and saved.get(app.id) != app.web.port:
        found = {**saved, app.id: app.web.port}
        save_state(paths.state_dir / "loja.json", {"version": 1, "ports": found})


def on_port(app: App, port: int) -> App:
    if app.web is None:
        return app
    note = app.web.note.replace("{port}", str(port))
    return replace(app, web=replace(app.web, port=port, note=note))


def here(app: App, chosen: Mapping[str, int]) -> App:
    """O app na porta em que ele ficou neste aparelho."""
    return on_port(app, chosen.get(app.id, app.web.port)) if app.web else app


def tied(app: App, home: Path) -> bool:
    """A config já escrita traz a porta? Aí ela não pode mais mudar sozinha."""
    files = app.web.files if app.web else ()
    return any("{port}" in text and (data_dir(app, home) / name).exists() for name, text in files)


def prefix() -> str:
    return os.environ.get("PREFIX", "/data/data/com.termux/files/usr")


def _fill(app: App, home: Path, parts: tuple[str, ...], programs: Path | None) -> list[str]:
    places = {
        "data": str(data_dir(app, home)),
        "home": str(home),
        "prefix": prefix(),
        "port": str(app.web.port) if app.web else "",
    }
    filled: list[str] = []
    for part in parts:
        if part == "{open}" and app.outside:
            place = (programs or home / ".local/share/ryx/programas") / app.id
            filled += outside.opener(app.outside, place, prefix(), data_dir(app, home))
        else:
            filled.append(part.format_map(places) if "{" in part else part)
    return filled


def command(app: App, home: Path, programs: Path | None = None) -> list[str]:
    if app.web is None:
        raise UserError(f"{app.name} não tem página própria; abra pelo terminal")
    return _fill(app, home, app.web.argv, programs)


def prepare(app: App, home: Path, programs: Path | None = None) -> list[str] | None:
    """Cria a pasta e os arquivos da primeira vez, sem tocar nos que já existem.

    Devolve o comando que ainda falta rodar antes de abrir, se houver.
    """
    if app.web is None:
        return None
    folder = data_dir(app, home)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in app.web.folders:
        (folder / name).mkdir(exist_ok=True, mode=0o700)
    for name, text in app.web.files:
        body = text.replace("{data}", str(folder)).replace("{secret}", secrets.token_urlsafe(18))
        body = body.replace("{prefix}", prefix()).replace("{port}", str(app.web.port))
        if "{password}" in body:  # a mesma senha que a pessoa vê em senha.txt
            body = body.replace("{password}", (folder / SECRET).read_text(encoding="utf-8").strip())
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        try:
            fd = os.open(folder / name, flags, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(body)
    if app.web.setup and not (folder / app.web.made).exists():
        return _fill(app, home, app.web.setup, programs)
    return None


def manifest(app: App) -> dict[str, object]:
    """O app no formato do ADR-0007, para o validador conferir."""
    if app.web is None:
        raise UserError(f"{app.name} não tem página própria")
    folder = f"ryx-apps/{app.id}"
    return {
        "id": app.id,
        "name": app.name,
        "version": app.outside.version if app.outside else "repositório do Termux",
        "kind": app.outside.registry if app.outside else "termux-pkg",
        "package": app.outside.name if app.outside else app.package,
        "bind": "127.0.0.1",
        "port": app.web.port,
        "data_dir": folder,
        "service": {"name": app.service, "run": command(app, Path("/home"))},
        "route": {"path_prefix": f"/{app.id}"},
        "health": {"path": app.web.health, "expect_status": 200, "timeout_s": 10},
        "uninstall": {"remove_dirs": []},
        "personal_data": False,
    }


def programs(paths: Paths) -> dict[str, str | None]:
    """Os de fora do Termux que estão instalados, e por que instalar de novo, se for o caso."""
    return {
        app.id: outside.stale(paths, app.id, app.outside)
        for app in APPS
        if app.outside and outside.version(paths, app.id)
    }


def kits(
    installed: set[str] | None, services: Mapping[str, str] | None = None
) -> list[dict[str, object]]:
    """Os conjuntos e quanto deles já está instalado e no ar. Sem medida, None."""
    return [
        {
            "id": kit.id,
            "name": kit.name,
            "about": kit.about,
            "apps": [CATALOGUE[name].name for name in kit.apps],
            "mb": sum(CATALOGUE[name].mb for name in kit.apps),
            "missing": None
            if installed is None
            else sum(CATALOGUE[name].package not in installed for name in kit.apps),
            "serves": len(kit.served),
            "up": None
            if services is None
            else sum(services.get(app.service) == "RUNNING" for app in kit.served),
        }
        for kit in KITS.values()
    ]


def overview(
    installed: set[str] | None,
    services: Mapping[str, str],
    late: Mapping[str, str | None] | None = None,
    chosen: Mapping[str, int] | None = None,
) -> list[dict[str, object]]:
    """A vitrine com o estado de cada app. `installed` None vira desconhecido, nunca "não".

    `installed` traz os pacotes do Termux e os ids dos programas de fora; `late`, os atrasados.

    O endereço usa `localhost`: o cookie do painel é de `127.0.0.1`, e o app aberto não o recebe.
    """
    return [
        {
            "id": app.id,
            "name": app.name,
            "group": app.group,
            "about": app.about,
            "mb": app.mb,
            "installed": None if installed is None else app.package in installed,
            "start": app.start or None,
            "url": f"http://localhost:{app.web.port}" if app.web and app.web.page else None,
            "address": f"127.0.0.1:{app.web.port}" if app.web else None,
            "serves": app.web is not None,
            "package": app.package,
            "note": app.web.note if app.web else "",
            "service": services.get(app.service),
            "unit": app.service,
            "from": app.outside.place if app.outside else "Termux",
            "ram": app.ram or None,
            "update": (late or {}).get(app.id),
        }
        for app in (here(item, chosen or {}) for item in APPS)
    ]


def healthy(app: store.App, wait_s: float | None = None) -> bool:
    """O app responde na porta dele? Tenta até o prazo: programa grande demora a abrir."""
    if app.web is None:
        return False
    end = time.monotonic() + (app.web.wait if wait_s is None else wait_s)
    while not app.web.page:  # banco ou fila: não fala HTTP, basta aceitar conexão
        if device.port_open(app.web.port):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(1)
    while True:
        connection = http.client.HTTPConnection("127.0.0.1", app.web.port, timeout=3)
        try:
            connection.request("GET", app.web.health)
            if connection.getresponse().status < 500:
                return True
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        if time.monotonic() >= end:
            return False
        time.sleep(1)
