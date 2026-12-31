"""Programas de fora do repositório do Termux: npm e PyPI (ADR-0031).

- Só o que está na vitrine, na versão escrita nela, que já foi aberta num celular.
- Nenhum pacote executa nada enquanto é instalado: o npm vai com `--ignore-scripts` e o pip só
  aceita pacote pronto. Dependência publicada depois do dia da prova não entra.
- Cada programa numa pasta só dele. A nova é montada ao lado, aberta uma vez e só então troca.
- Roda com as mesmas permissões do Termux, como qualquer app da loja.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from ryx.core.locks import LockBusy, exclusive
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.text import printable
from ryx.host.projects import Runner, venv

NPM, PYPI = "npm", "pypi"
SITES = {NPM: "https://www.npmjs.com/package/", PYPI: "https://pypi.org/project/"}
PLACES = {NPM: "npm", PYPI: "PyPI"}
INSTALL_S = 1500
TRY_S = 120
RECEIPT = "ryx.json"
SIGN = "# posto aqui pela loja do ryx: "
OLD = ".antes"


@dataclass(frozen=True)
class Outside:
    registry: str
    name: str
    version: str
    day: str  # quando foi aberto num celular
    entry: str  # npm: o arquivo que o Node.js abre; PyPI: o módulo
    command: str = ""  # o nome no terminal; vazio se só serve como página
    needs: tuple[str, ...] = ()  # pacotes do Termux, além do Node.js ou do pip
    env: tuple[str, ...] = ()  # variáveis dele, no serviço e no terminal; `{data}` é a pasta do app

    @property
    def site(self) -> str:
        return SITES[self.registry] + self.name

    @property
    def place(self) -> str:
        return PLACES[self.registry]


def root(paths: Paths) -> Path:
    return paths.data_dir / "programas"


def base(item: Outside) -> set[str]:
    """Os pacotes do Termux embaixo dele: se um muda, o programa no ar precisa religar."""
    return {"nodejs", "nodejs-lts"} if item.registry == NPM else {"python"}


def packages(item: Outside, installed: set[str]) -> list[str]:
    """O que falta do Termux para instalar e abrir."""
    if item.registry == NPM:
        # As duas versões do Node.js não convivem: a que a pessoa já tem fica.
        needs = [] if base(item) & installed else ["nodejs"]
        needs.append("npm")
    else:
        needs = ["python-pip"]
    return [name for name in (*needs, *item.needs) if name not in installed]


def _python() -> str:
    return f"{sys.version_info.major}.{sys.version_info.minor}"


def receipt(paths: Paths, app_id: str) -> dict[str, str] | None:
    try:
        data = json.loads((root(paths) / app_id / RECEIPT).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("version"), str):
        return None
    return {key: value for key, value in data.items() if isinstance(value, str)}


def version(paths: Paths, app_id: str) -> str | None:
    found = receipt(paths, app_id)
    return found["version"] if found else None


def stale(paths: Paths, app_id: str, item: Outside) -> str | None:
    """Por que instalar de novo: versão nova na vitrine, ou Python trocado embaixo dele."""
    found = receipt(paths, app_id)
    if found is None:
        return None
    if found["version"] != item.version:
        return f"{found['version']} -> {item.version}"
    if item.registry == PYPI and found.get("python") != _python():
        return f"o Python agora é o {_python()}"
    return None


def opener(item: Outside, place: Path, prefix: str, data: Path) -> list[str]:
    """O começo do comando, com caminho inteiro: serviço não tem o PATH do terminal."""
    env = [part.replace("{data}", str(data)) for part in item.env]
    start = [f"{prefix}/bin/env", *env] if env else []
    if item.registry == NPM:
        return [*start, f"{prefix}/bin/node",
                str(place / "node_modules" / item.name / item.entry)]  # fmt: skip
    return [*start, str(place / "v" / "bin" / "python"), "-m", item.entry]


def _npm() -> list[str]:
    """O npm aberto pelo Node.js: assim não depende do `#!/usr/bin/env`, que falta no Android."""
    node, npm = shutil.which("node"), shutil.which("npm")
    if node is None or npm is None:
        raise UserError("falta o Node.js ou o npm; instale com: pkg install nodejs npm")
    return [node, str(Path(npm).resolve())]


def until(item: Outside) -> str:
    """O dia da prova inteiro: só a data cortaria à meia-noite o que saiu nele."""
    return f"{item.day}T23:59:59Z"


def steps(item: Outside, place: Path) -> list[list[str]]:
    if item.registry == NPM:
        return [
            [*_npm(), "install", "--prefix", str(place), "--cache", str(place / ".cache"),
             "--registry", "https://registry.npmjs.org/", "--ignore-scripts", "--omit=dev",
             "--no-audit", "--no-fund", "--before", until(item), f"{item.name}@{item.version}"]
        ]  # fmt: skip
    python = str(place / "v" / "bin" / "python")
    return [
        venv(str(place / "v")),
        [python, "-m", "pip", "--isolated", "install", "--index-url", "https://pypi.org/simple",
         "--only-binary=:all:", "--no-cache-dir", "--disable-pip-version-check",
         "--uploaded-prior-to", until(item), f"{item.name}=={item.version}"],
    ]  # fmt: skip


@contextlib.contextmanager
def alone(paths: Paths, app_id: str) -> Iterator[None]:
    try:
        with exclusive(paths.state_dir / f"programa-{app_id}.lock"):
            yield
    except LockBusy as exc:
        raise UserError(f"já há uma instalação de {app_id} em andamento") from exc


def build(paths: Paths, app_id: str, item: Outside, run: Runner, prefix: str) -> Path:
    """Monta e abre uma vez, ao lado da que está em uso. Devolve a pasta pronta para `swap`."""
    shelf = root(paths)
    shelf.mkdir(parents=True, exist_ok=True, mode=0o700)
    for left in shelf.glob(f".novo-{app_id}-*"):  # sobra de uma instalação interrompida
        shutil.rmtree(left, ignore_errors=True)
    place = Path(tempfile.mkdtemp(prefix=f".novo-{app_id}-", dir=shelf))
    try:
        for command in steps(item, place):
            code, out = run(command, place, INSTALL_S)
            if code != 0:
                raise UserError(f"o {item.place} não instalou o {item.name}: {_tail(out)}")
        _check(item, place, prefix, run)
        for left in (".cache", ".prova"):
            shutil.rmtree(place / left, ignore_errors=True)
        sheet = {"version": item.version, "python": _python(), "from": item.registry}
        (place / RECEIPT).write_text(json.dumps(sheet), encoding="utf-8")
    except BaseException:
        shutil.rmtree(place, ignore_errors=True)
        raise
    return place


def swap(paths: Paths, app_id: str, place: Path) -> None:
    """Põe a nova no lugar. A anterior fica ao lado até `settle` ou `undo`."""
    final, old = root(paths) / app_id, root(paths) / f"{OLD}-{app_id}"
    if final.exists():
        shutil.rmtree(old, ignore_errors=True)
        os.rename(final, old)
    os.rename(place, final)


def _check(item: Outside, place: Path, prefix: str, run: Runner) -> None:
    if item.registry == NPM:
        sheet = place / "node_modules" / item.name / "package.json"
        try:
            got = json.loads(sheet.read_text(encoding="utf-8")).get("version")
        except (OSError, ValueError, AttributeError):
            got = None
        if got != item.version:
            raise UserError(f"veio outra versão do {item.name}; não troquei nada")
    trial = opener(item, place, prefix, place / ".prova")
    code, out = run([*trial, "--version"], place, TRY_S)
    if code != 0:
        raise UserError(f"o {item.name} instalou, mas não abre aqui: {_tail(out)}")


def _tail(out: str) -> str:
    return " / ".join(printable(x, 200) for x in out.strip().splitlines()[-3:]) or "sem saída"


def undo(paths: Paths, app_id: str) -> bool:
    """Tira a que acabou de entrar e volta a anterior. False se não havia anterior."""
    final, old = root(paths) / app_id, root(paths) / f"{OLD}-{app_id}"
    shutil.rmtree(final, ignore_errors=True)
    if not old.is_dir():
        return False
    os.rename(old, final)
    return True


def settle(paths: Paths, app_id: str) -> None:
    shutil.rmtree(root(paths) / f"{OLD}-{app_id}", ignore_errors=True)


def remove(paths: Paths, app_id: str, item: Outside, prefix: str) -> None:
    """Tira o programa e o comando dele. Os dados que ele gravou ficam em `ryx-apps`."""
    path = _command(item, prefix)
    if path is not None and _ours(path, app_id):
        path.unlink()
    settle(paths, app_id)
    shutil.rmtree(root(paths) / app_id)


# ---- o comando no terminal ----------------------------------------------------------------------


def _command(item: Outside, prefix: str) -> Path | None:
    return Path(prefix) / "bin" / item.command if item.command else None


def _ours(path: Path, app_id: str) -> bool:
    try:
        with path.open(encoding="utf-8") as handle:
            return handle.read(4096).splitlines()[1:2] == [f"{SIGN}{app_id}"]
    except (OSError, ValueError):
        return False


def publish(paths: Paths, app_id: str, item: Outside, prefix: str, data: Path) -> str | None:
    """Põe o comando no terminal. None se o nome já é de outro programa: ele não é tocado."""
    path = _command(item, prefix)
    if path is None:
        return None
    if os.path.lexists(path) and not _ours(path, app_id):
        return None
    line = " ".join(f"'{part}'" for part in opener(item, root(paths) / app_id, prefix, data))
    text = f'#!{prefix}/bin/sh\n{SIGN}{app_id}\nexec {line} "$@"\n'
    fd, temp = tempfile.mkstemp(prefix=".ryx-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.chmod(temp, 0o755)  # noqa: S103 — programa do terminal, na pasta só deste usuário
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return item.command
