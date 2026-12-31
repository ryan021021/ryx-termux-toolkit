"""Pôr um programa seu no ar, como numa VPS (ADR-0026).

- A origem é uma pasta deste aparelho ou um repositório `https://`. O ryx descobre o tipo,
  instala o que o projeto pede, abre e confere se respondeu.
- Cada publicação é uma pasta nova. Se a nova não ficar de pé, a anterior volta sozinha.
- O serviço chama sempre o mesmo comando (`ryx projects exec`): trocar de versão não muda o
  cadastro.
- O projeto instala e roda com as permissões do Termux, sem isolamento. Por isso o painel só põe
  no ar o que já foi baixado (`repos.py`); pasta ou endereço direto é só no terminal.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess  # noqa: S404
import sys
import time
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ryx.core.locks import LockBusy, exclusive
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.state import save_state
from ryx.core.text import printable
from ryx.host import web

VERSION = 1
NAME_RE = re.compile(r"[a-z][a-z0-9-]{0,23}")
SITE_RE = re.compile(r"[A-Za-z0-9.-]+(:[0-9]{1,5})?")
ENV_RE = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
RESERVED = {"PORT", "HOST", "PATH", "HOME", "PREFIX", "LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONPATH"}
PREFIX = "proj-"
KEPT = 3
PORTS = range(8900, 9000)
MAX_BYTES = 2 * 1024**3
MAX_FILES = 200_000
MAX_TEXT = 1024**2
SKIP = {".git", "node_modules", ".venv", "__pycache__"}
ENTRIES = ("main.py", "app.py", "server.py", "bot.py", "index.js", "server.js", "bot.js")
INSTALL_S, CLONE_S = 1800, 900
HEALTH_S, GUESS_S = 60, 20

Runner = Callable[[list[str], Path, int], tuple[int, str]]


@dataclass(frozen=True)
class Kind:
    id: str
    name: str
    command: list[str]
    installs: list[list[str]]
    web: bool | None  # espera que responda numa porta? None: não dá para saber pelos arquivos


def state_path(paths: Paths) -> Path:
    return paths.state_dir / "projetos.json"


def env_path(paths: Paths, name: str) -> Path:
    return paths.config_dir / "projetos" / f"{name}.json"


def root(paths: Paths, name: str) -> Path:
    if not NAME_RE.fullmatch(name):
        raise UserError("nome do projeto: letras minúsculas, números e hífen, até 24")
    return paths.home / "ryx-projetos" / name


def service_name(name: str) -> str:
    return PREFIX + name


def load(paths: Paths) -> dict[str, dict[str, Any]]:
    path = state_path(paths)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data["projects"]
        good = data["version"] == VERSION and all(map(_good, items.items()))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        good = False
    if not good:
        raise UserError(f"{path}: formato inválido; confira o arquivo antes de continuar")
    return items


def _good(pair: tuple[str, Any]) -> bool:
    name, item = pair
    return bool(
        NAME_RE.fullmatch(name)
        and all(isinstance(item[key], str) for key in ("source", "from"))
        and type(item["port"]) is int
        and isinstance(item["versions"], list)
        and all(map(_good_version, item["versions"]))
        and item["current"] in [None, *(v["id"] for v in item["versions"])]
    )


def _good_version(item: dict[str, Any]) -> bool:
    command = item["command"]
    return bool(
        re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{4}", item["id"])
        and type(item["at"]) is int
        and isinstance(item["title"], str)
        and isinstance(item["web"], bool | None)
        and isinstance(command, list)
        and command
        and all(isinstance(part, str) for part in command)
    )


def _change(paths: Paths, work: Callable[[dict[str, Any]], None]) -> None:
    paths.state_dir.mkdir(parents=True, exist_ok=True)
    with exclusive(paths.state_dir / "projetos.lock", 5.0):
        items = load(paths)
        work(items)
        save_state(state_path(paths), {"version": VERSION, "projects": items})


# ---- origem -------------------------------------------------------------------------------------


def check_source(text: str) -> tuple[str, str]:
    """("git", endereço) ou ("pasta", caminho)."""
    if "://" in text or text.startswith("git@"):
        parts = urllib.parse.urlsplit(text)
        if parts.scheme != "https" or not parts.hostname:
            raise UserError("repositório só por https://")
        if "@" in parts.netloc:  # `https://@site` também: usuário vazio ainda é usuário
            raise UserError("tire a senha do endereço; para repositório fechado, use o git daqui")
        plain = SITE_RE.fullmatch(parts.netloc) and web.URL_RE.fullmatch(text)
        if not plain or parts.query or parts.fragment:
            raise UserError("endereço não aceito")
        return "git", text
    folder = Path(text).expanduser().resolve()
    if not folder.is_dir():
        raise UserError(f"a pasta não existe: {folder}")
    return "pasta", str(folder)


def run_command(command: list[str], folder: Path, timeout: int) -> tuple[int, str]:
    """Roda sem shell e devolve o fim da saída. Estourou o tempo, mata tudo o que ele abriu."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "CI": "1", "NO_COLOR": "1"}
    process = subprocess.Popen(  # noqa: S603
        command, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, start_new_session=True,
    )  # fmt: skip
    try:
        out = process.communicate(timeout=timeout)[0]
    except BaseException as exc:
        import signal

        with contextlib.suppress(OSError, AttributeError):
            os.killpg(process.pid, signal.SIGKILL)
        process.kill()
        process.communicate()
        if isinstance(exc, subprocess.TimeoutExpired):
            return 124, f"passou de {timeout} s"
        raise
    return process.returncode, out[-8000:].decode("utf-8", "replace")


def must(run: Runner, command: list[str], folder: Path, timeout: int, what: str) -> None:
    code, out = run(command, folder, timeout)
    if code != 0:
        tail = " / ".join(printable(x, 200) for x in out.strip().splitlines()[-4:])
        raise UserError(f"{what} não deu certo ({code}): {tail}")


def fetch(source: tuple[str, str], target: Path, run: Runner = run_command) -> None:
    kind, where = source
    if kind == "git":
        if shutil.which("git") is None:
            raise UserError("falta o git; instale com: pkg install git")
        command = ["git", "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
                   "clone", "--depth", "1", "--", where, str(target)]  # fmt: skip
        must(run, command, target.parent, CLONE_S, "baixar o repositório")
        shutil.rmtree(target / ".git", ignore_errors=True)
        return
    origin, count, size = Path(where), 0, 0
    if target.resolve().is_relative_to(origin.resolve()):  # um atalho não esconde a pasta
        raise UserError("escolha a pasta do projeto, e não uma que contém o próprio ryx")
    for folder, dirs, names in os.walk(origin):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for name in names:
            with contextlib.suppress(OSError):
                size += os.lstat(os.path.join(folder, name)).st_size
            count += 1
            if count > MAX_FILES or size > MAX_BYTES:
                raise UserError("pasta grande demais para um projeto (até 2 GB)")
    shutil.copytree(origin, target, symlinks=True, ignore=shutil.ignore_patterns(*SKIP))


# ---- tipo ---------------------------------------------------------------------------------------


def _small(path: Path) -> str:
    """O texto de um arquivo comum. Num repositório de fora, um atalho pode apontar para o que
    nunca acaba, como /dev/zero."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_TEXT:
        raise OSError("não é um arquivo pequeno")
    return path.read_text(encoding="utf-8")


def _procfile(folder: Path) -> dict[str, str]:
    try:
        text = _small(folder / "Procfile")
    except (OSError, UnicodeDecodeError):
        return {}
    found = {}
    for line in text.splitlines():
        name, colon, command = line.partition(":")
        if colon and command.strip() and not line.startswith("#"):
            found.setdefault(name.strip(), command.strip())
    return found


def _package(folder: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(_small(folder / "package.json"))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def venv(folder: str) -> list[str]:
    """Ambiente que enxerga os pacotes do sistema: muita coisa com C só instala por eles.

    O Python do Termux vem sem o pip embutido, e criar o ambiente com um falha. Se o sistema já
    tem o pip, o do sistema serve.
    """
    base = [sys.executable, "-m", "venv", "--system-site-packages"]
    shared = sys.prefix == sys.base_prefix and importlib.util.find_spec("pip") is not None
    return [*base, "--without-pip", folder] if shared else [*base, folder]


def detect(folder: Path) -> Kind:
    """O tipo do projeto pelos arquivos dele. Um `Procfile` manda sobre o resto."""
    installs: list[list[str]] = []
    package = _package(folder)
    python = folder / ".venv" / "bin" / "python"
    if package is not None:
        clean = "ci" if (folder / "package-lock.json").is_file() else "install"
        installs.append(["npm", clean, "--omit=dev", "--no-audit", "--no-fund"])
    needs = (folder / "requirements.txt").is_file()
    if needs:
        installs.append(venv(".venv"))
        installs.append([str(python), "-m", "pip", "install", "-r", "requirements.txt"])
    proc = _procfile(folder)
    for role in ("web", "worker"):
        if role in proc:
            command = ["sh", "-c", f"exec {proc[role]}"]
            return Kind("procfile", f"Procfile ({role})", command, installs, role == "web")
    scripts = package.get("scripts") if package else None
    if isinstance(scripts, dict) and isinstance(scripts.get("start"), str):
        return Kind("node", "Node.js", ["npm", "start"], installs, None)
    runner = str(python) if needs else sys.executable
    for name in ENTRIES:
        if (folder / name).is_file():
            is_python = name.endswith(".py")
            command = [runner if is_python else "node", name]
            title = "Python" if is_python else "Node.js"
            return Kind("python" if is_python else "node", title, command, installs,
                        False if name.startswith("bot") else None)  # fmt: skip
    for place in (folder, folder / "dist", folder / "public"):
        if (place / "index.html").is_file():
            command = [sys.executable, "-m", "http.server", "--bind", "127.0.0.1",
                       "--directory", str(place.relative_to(folder)), "$PORT"]  # fmt: skip
            return Kind("site", "Site estático", command, [], True)
    raise UserError(
        "não reconheci o projeto: ponha um Procfile com 'web: comando', um package.json com start, "
        "um main.py ou um index.html"
    )


def free_port(taken: set[int], among: range = PORTS) -> int:
    for port in among:
        if port in taken:
            continue
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise UserError(f"não achei porta livre entre {among[0]} e {among[-1]}")


# ---- publicar -----------------------------------------------------------------------------------


@dataclass
class Hands:
    """O que a publicação faz fora dos arquivos; os testes trocam."""

    restart: Callable[[str], None]  # põe o serviço no ar com a versão de agora
    answers: Callable[[int, float], bool]  # responde na porta dentro do prazo?
    alive: Callable[[str], bool]
    say: Callable[[str], None]
    run: Runner = run_command


def publish(paths: Paths, name: str, source: str, port: int | None, hands: Hands) -> dict[str, Any]:
    """Baixa, instala, abre e confere. Se a nova não ficar de pé, volta a anterior."""
    where = check_source(source)
    base = root(paths, name)
    old = load(paths).get(name)
    try:
        with exclusive(paths.state_dir / f"projeto-{name}.lock"):
            return _publish(paths, name, base, where, port, old, hands)
    except LockBusy as exc:
        raise UserError(f"já há uma publicação de {name} em andamento") from exc


def _publish(
    paths: Paths, name: str, base: Path, where: tuple[str, str], port: int | None,
    old: dict[str, Any] | None, hands: Hands,
) -> dict[str, Any]:  # fmt: skip
    ident = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
    folder = base / ident
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    taken = {item["port"] for key, item in load(paths).items() if key != name}
    if port in taken:
        raise UserError(f"a porta {port} já é de outro projeto")
    chosen = port or (old["port"] if old else free_port(taken))
    try:
        # O nome final já na instalação: um ambiente do Python não aceita mudar de pasta.
        fetch(where, folder, hands.run)
        kind = detect(folder)
        hands.say(f"tipo: {kind.name}")
        for command in kind.installs:
            hands.say(f"instalando: {' '.join(command[:4])}")
            must(hands.run, command, folder, INSTALL_S, "instalar")
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    version = {"id": ident, "at": int(time.time()), "kind": kind.id, "title": kind.name,
               "command": kind.command, "web": kind.web}  # fmt: skip

    def add(items: dict[str, Any]) -> None:
        item = items.setdefault(name, {"versions": [], "current": None})
        item |= {"source": where[1], "from": where[0], "port": chosen}
        item["versions"] = [*item["versions"], version]
        item["current"] = ident

    _change(paths, add)
    problem, web = _try(name, chosen, kind.web, hands)
    if problem is None:
        _change(paths, lambda items: items[name]["versions"][-1].update(web=web))
        _tidy(paths, name)
        return load(paths)[name]
    before = old["current"] if old else None

    def back(items: dict[str, Any]) -> None:
        item = items[name]
        item["versions"] = [v for v in item["versions"] if v["id"] != ident]
        item["current"] = before
        if old:
            item |= {"source": old["source"], "from": old["from"], "port": old["port"]}

    if before is None:  # primeira: fica, parada, para a pessoa ver o registro e arrumar
        raise UserError(f"{name} não ficou de pé ({problem}); veja: ryx projects logs {name}")
    _change(paths, back)
    shutil.rmtree(folder, ignore_errors=True)
    again, _web = _try(name, old["port"], _version(old, before)["web"], hands)
    end = "a versão anterior voltou" if again is None else f"a anterior também não subiu ({again})"
    raise UserError(f"a versão nova não ficou de pé ({problem}); {end}")


def _try(name: str, port: int, web: bool | None, hands: Hands) -> tuple[str | None, bool]:
    """(o que deu errado, tem página?). Sem saber se é site, ficar de pé já serve."""
    try:
        hands.restart(name)
    except UserError as exc:
        return str(exc), bool(web)
    if web is False:
        return None, False
    if hands.answers(port, HEALTH_S if web else GUESS_S):
        return None, True
    if web is None and hands.alive(name):
        return None, False
    return f"não respondeu na porta {port}", True


def _version(item: dict[str, Any], ident: str | None) -> dict[str, Any]:
    for version in item["versions"]:
        if version["id"] == ident:
            return version
    raise UserError("essa versão não existe mais")


def _tidy(paths: Paths, name: str) -> None:
    """Ficam as últimas versões. Pasta que não é versão registrada (instalação cortada) sai."""

    def keep(items: dict[str, Any]) -> None:
        items[name]["versions"] = items[name]["versions"][-KEPT:]

    _change(paths, keep)
    known = {version["id"] for version in load(paths)[name]["versions"]}
    for folder in root(paths, name).iterdir():
        if folder.name not in known and re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{4}", folder.name):
            shutil.rmtree(folder, ignore_errors=True)


def rollback(paths: Paths, name: str, hands: Hands) -> str:
    item = get(paths, name)
    idents = [version["id"] for version in item["versions"]]
    place = idents.index(item["current"]) if item["current"] in idents else 0
    if place == 0:
        raise UserError(f"{name} não tem versão anterior guardada")
    target = idents[place - 1]
    _change(paths, lambda items: items[name].update(current=target))
    problem, _web = _try(name, item["port"], _version(item, target)["web"], hands)
    if problem:
        raise UserError(f"voltei para {target}, mas ela não ficou de pé ({problem})")
    return target


def get(paths: Paths, name: str) -> dict[str, Any]:
    found = load(paths).get(name)
    if found is None:
        raise UserError(f"projeto não encontrado: {printable(name, 40)}")
    return found


def forget(paths: Paths, name: str) -> None:
    """Apaga as cópias publicadas e a config. A pasta de origem da pessoa não é tocada."""
    get(paths, name)
    _change(paths, lambda items: items.pop(name))
    shutil.rmtree(root(paths, name), ignore_errors=True)
    env_path(paths, name).unlink(missing_ok=True)


# ---- variáveis ----------------------------------------------------------------------------------


def variables(paths: Paths, name: str) -> dict[str, str]:
    path = env_path(paths, name)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if all(ENV_RE.fullmatch(k) and isinstance(v, str) for k, v in data.items()):
            return data
    except (OSError, ValueError, AttributeError, RecursionError):
        pass
    raise UserError(f"{path}: formato inválido")  # sem citar o conteúdo: tem segredo


def set_variable(paths: Paths, name: str, key: str, value: str | None) -> None:
    get(paths, name)
    if not ENV_RE.fullmatch(key) or key in RESERVED:
        raise UserError("nome da variável: letras maiúsculas, números e _; as do sistema não")
    if value is not None and ("\0" in value or len(value) > 8000):
        raise UserError("valor não aceito")
    found = variables(paths, name)
    found.pop(key, None)
    if value is not None:
        found[key] = value
    path = env_path(paths, name)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    save_state(path, found)


def prepare_exec(
    paths: Paths, name: str, env: Mapping[str, str]
) -> tuple[list[str], Path, dict[str, str]]:
    """(comando, pasta, ambiente) da versão de agora, para o serviço virar o programa."""
    item = get(paths, name)
    version = _version(item, item["current"])
    folder = root(paths, name) / version["id"]
    if not folder.is_dir():
        raise UserError(f"a pasta da versão sumiu: {folder}")
    port = str(item["port"])
    command = [port if part == "$PORT" else part for part in version["command"]]
    inherited = {k: v for k, v in env.items() if not k.startswith("RYX_") and k != "PYTHONPATH"}
    fresh = {"PYTHONUNBUFFERED": "1", **inherited, **variables(paths, name)}
    return command, folder, {**fresh, "PORT": port, "HOST": "127.0.0.1"}


def overview(paths: Paths) -> list[dict[str, Any]]:
    """Sem valor de variável nenhuma, só os nomes."""
    found = []
    for name, item in load(paths).items():
        current = next((v for v in item["versions"] if v["id"] == item["current"]), None)
        try:
            keys = sorted(variables(paths, name))
        except UserError:
            keys = []
        found.append(
            {
                "name": name,
                "service": service_name(name),
                "source": item["source"],
                "from": item["from"],
                "port": item["port"],
                "kind": current["title"] if current else None,
                "web": bool(current and current["web"]),
                "at": current["at"] if current else None,
                "versions": len(item["versions"]),
                "variables": keys,
            }
        )
    return found
