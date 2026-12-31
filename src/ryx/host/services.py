"""Serviços do servidor no celular, pelo runit do Termux (ADR-0014).

O runit religa o que cair; o ryx cadastra, liga, desliga e lê. Vale para qualquer aparelho com
Termux, sem root. Cada programa cadastrado leva o próprio SHA-256: o ryx só apaga o que ele mesmo
escreveu e ninguém mexeu depois. Quem decide se grava é quem chama, com `permissions.decide`.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from ryx.core.outcome import UserError
from ryx.core.platform import run_status
from ryx.core.text import printable

NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
STATUS_RE = re.compile(r"(run|down|finish): [^:]+: (?:\(pid (\d+)\) )?(\d+)s")
RUNNING, STOPPED, FAILING, UNKNOWN = "RUNNING", "STOPPED", "FAILING", "UNKNOWN"
ACTIONS = ("start", "stop", "restart", "enable", "disable")
SEAL = "# ryx-sha256: "
TAI64_UNIX = 2**62 + 10  # como o runit conta: o segundo zero do Unix em TAI64
SV_TIMEOUT_S = 20.0
SETTLE_S = 2.0  # programa que morre ao abrir morre antes disso
FORCE_S = 15  # segundo prazo, antes de encerrar à força
RETRY_PAUSE_S = 10  # sem a pausa, o runit religa a cada segundo e gasta a bateria
MAX_ARGS, MAX_ARG_CHARS = 64, 1024
MAX_LISTED = 64
LOG_TAIL_BYTES = 64 * 1024
OWN_FILES = {"run", "finish", "down", "log", "supervise"}

Status = Callable[..., "tuple[int, str] | None"]


@dataclass(frozen=True)
class ServiceInfo:
    name: str
    state: str
    enabled: bool  # volta sozinho quando o supervisor liga
    pid: int | None
    seconds: int | None  # há quanto tempo está neste estado
    managed: bool  # cadastrado pelo ryx e sem mudança depois
    detail: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def check_name(name: str) -> str:
    if not NAME_RE.fullmatch(name):
        raise UserError(
            f"nome de serviço inválido: {printable(name, 60)!r} (use a-z, 0-9, - e _, até 32)"
        )
    return name


def check_command(
    command: list[str], folder: Path, which: Callable[[str], str | None] = shutil.which
) -> list[str]:
    """O comando da pessoa conferido, com o caminho completo do programa."""
    if not command:
        raise UserError("diga o programa depois de --exec, por exemplo: --exec python app.py")
    if len(command) > MAX_ARGS or any(len(arg) > MAX_ARG_CHARS for arg in command):
        raise UserError("comando grande demais; ponha num arquivo e cadastre o arquivo")
    for text in (*command, str(folder)):
        if text != printable(text, MAX_ARG_CHARS):
            raise UserError("o comando tem caractere de controle ou quebra de linha")
    if not folder.is_dir():
        raise UserError(f"a pasta não existe: {folder}")
    given = command[0]
    path = which(str(folder / given) if os.path.dirname(given) else given)
    if path is None:
        raise UserError(f"programa não encontrado, ou sem permissão de execução: {given}")
    return [os.path.abspath(path), *command[1:]]


def tail_file(path: Path, name: str, lines: int) -> list[str] | None:
    """As últimas linhas de um registro; None se ele nunca foi escrito."""
    try:
        with path.open("rb") as handle:
            start = max(0, handle.seek(0, os.SEEK_END) - LOG_TAIL_BYTES)
            handle.seek(start)
            found = handle.read(LOG_TAIL_BYTES).decode("utf-8", "replace").splitlines()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise UserError(f"não consegui ler o registro de {name}: {exc.strerror}") from exc
    # Com o arquivo cortado, a primeira linha veio pela metade e podia esconder um segredo.
    return found[1 if start else 0 :][-lines:]


def _digest(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def peek(folder: Path, now: Callable[[], float] = time.time) -> tuple[str, int | None, int] | None:
    """(estado, pid, segundos) direto do arquivo que o runsv mantém, sem abrir o `sv`.

    Abrir um processo por serviço a cada olhada gasta bateria. O formato é o que o próprio `sv` lê:
    20 bytes, com a hora em TAI64N, o pid e a fase. None se algo não bater: aí vale o `sv`.
    """
    supervise = folder / "supervise"
    try:
        # Sem ninguém lendo o FIFO `ok`, o runsv morreu e o arquivo é velho.
        os.close(os.open(supervise / "ok", os.O_WRONLY | getattr(os, "O_NONBLOCK", 0)))
        raw = (supervise / "status").read_bytes()
    except OSError:
        return None
    if len(raw) != 20 or raw[19] not in (0, 1, 2):
        return None
    pid = int.from_bytes(raw[12:16], "little")
    since = int.from_bytes(raw[:8], "big") - TAI64_UNIX
    state = (STOPPED, RUNNING, FAILING)[raw[19]]
    return state, pid or None, max(0, int(now()) - since)


class Runit:
    def __init__(
        self,
        prefix: Path,
        status: Status = run_status,
        which: Callable[[str], str | None] = shutil.which,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.prefix = prefix
        self.root = prefix / "var" / "service"
        self.logs = prefix / "var" / "log" / "sv"
        self._status, self._which, self._sleep = status, which, sleep

    # ---- leitura -------------------------------------------------------------------------------

    @property
    def installed(self) -> bool:
        return self._which("sv") is not None and self.root.is_dir()

    def require(self) -> None:
        if not self.installed:
            raise UserError(
                "falta o supervisor de serviços; instale com: pkg install termux-services"
            )

    def _sv(self, *args: str) -> tuple[int, str]:
        # Sessão SSH sem login e o painel não trazem o SVDIR.
        command = ["env", f"SVDIR={self.root}", "sv", *args]
        return self._status(command, timeout=SV_TIMEOUT_S) or (-1, "o sv não respondeu")

    def names(self) -> list[str]:
        try:
            found = sorted(p.name for p in self.root.iterdir() if p.is_dir())
        except OSError:
            return []
        return [name for name in found if NAME_RE.fullmatch(name)][:MAX_LISTED]

    def supervising(self) -> bool | None:
        """O supervisor está de pé? None quando não há serviço por onde medir."""
        names = self.names()
        if not names:
            return None
        if any(peek(self.root / name) for name in names):
            return True
        return any(STATUS_RE.match(self._sv("status", name)[1]) for name in names)

    def folder(self, name: str) -> Path:
        path = self.root / check_name(name)
        if not path.is_dir():
            raise UserError(f"serviço não cadastrado: {name}")
        return path

    def info(self, name: str) -> ServiceInfo:
        path = self.folder(name)
        seen = peek(path)
        if seen is not None:
            state, pid, seconds = seen
            enabled = not (path / "down").exists()
            return ServiceInfo(name, state, enabled, pid, seconds, self.managed(name), "")
        out = self._sv("status", name)[1]
        match = STATUS_RE.match(out)
        state = UNKNOWN
        if match:
            state = {"run": RUNNING, "down": STOPPED, "finish": FAILING}[match[1]]
        return ServiceInfo(
            name=name,
            state=state,
            enabled=not (path / "down").exists(),
            pid=int(match[2]) if match and match[2] else None,
            seconds=int(match[3]) if match else None,
            managed=self.managed(name),
            detail="" if match else printable(out, 200) or "sem resposta do supervisor",
        )

    def list(self) -> list[ServiceInfo]:
        return [self.info(name) for name in self.names()]

    def pids(self) -> dict[str, int]:
        """Só quem está no ar, lendo o arquivo do runsv: barato o bastante para poucos segundos."""
        seen = {name: peek(self.root / name) for name in self.names()}
        return {name: x[1] for name, x in seen.items() if x and x[0] == RUNNING and x[1]}

    def tail(self, name: str, lines: int) -> list[str] | None:
        """Fim do registro do serviço; None se ele nunca gravou nada."""
        return tail_file(self.logs / self.folder(name).name / "current", name, lines)

    # ---- ações ---------------------------------------------------------------------------------

    def ensure_supervisor(self) -> None:
        self.require()
        if self.supervising() is not False:
            return
        self._status(["service-daemon", "start"], timeout=SV_TIMEOUT_S)
        for _ in range(8):  # o runsvdir olha a pasta a cada 5 s
            self._sleep(1)
            if self.supervising():
                return
        raise UserError("o supervisor não ligou; feche e abra o Termux e tente de novo")

    def act(self, name: str, action: str) -> ServiceInfo:
        """Faz e confere. Só volta sem erro se o serviço ficou como pedido."""
        if action not in ACTIONS:
            raise UserError(f"ação desconhecida: {printable(action, 40)}")
        path = self.folder(name)
        if action in ("enable", "disable"):
            mark = path / "down"
            if action == "enable":
                mark.unlink(missing_ok=True)
            else:
                mark.touch()
            return self.info(name)
        self.ensure_supervisor()
        self._wait_known(name)
        before = self.info(name).pid
        code, out = self._sv("-w", str(RETRY_PAUSE_S + 3), action, name)
        if action == "stop":
            found = self.info(name)
            if found.state != STOPPED:
                found = self._force(name)
            if found.state != STOPPED:
                raise UserError(f"{name} não parou: {printable(out, 200)}")
            return found
        first = self.info(name)
        if action == "restart" and before is not None and first.pid == before:
            self._force(name)  # não fechou para reabrir
            code, out = self._sv("-w", str(RETRY_PAUSE_S + 3), "start", name)
            first = self.info(name)
        self._sleep(SETTLE_S)
        found = self.info(name)
        if code != 0 or found.state != RUNNING or found.pid != first.pid:
            if action == "start":  # não fica tentando sem parar; o restart de algo que servia, sim
                self._sv("down", name)
            raise UserError(f"{name} não ficou de pé; veja o motivo com: ryx server logs {name}")
        return found

    def _force(self, name: str) -> ServiceInfo:
        """Mais um prazo para fechar e, por fim, à força. Só o que o ryx pôs no ar."""
        if not self.managed(name):
            return self.info(name)
        self._sv("-w", str(FORCE_S), "stop", name)
        found = self.info(name)
        if found.state != STOPPED:
            self._sv("kill", name)
            for _ in range(5):
                self._sleep(1)
                found = self.info(name)
                if found.state == STOPPED:
                    break
        return found

    def _wait_known(self, name: str) -> None:
        """Serviço recém-cadastrado leva até 5 s para o supervisor enxergar."""
        for _ in range(8):
            if self.info(name).state != UNKNOWN:
                return
            self._sleep(1)

    # ---- programas da pessoa -------------------------------------------------------------------

    def render(self, name: str, command: list[str], folder: Path) -> dict[str, str]:
        """Os arquivos do serviço. O comando entra citado, nunca como linha de shell da pessoa."""
        shell = f"#!{self.prefix}/bin/sh\n"
        body = (
            f"# Gerenciado pelo ryx. Para tirar: ryx server remove {name} --apply --yes\n"
            "exec 2>&1\n"
            f"cd {shlex.quote(str(folder))} || exit 1\n"
            f"exec {shlex.join(command)}\n"
        )
        return {
            "run": f"{shell}{SEAL}{_digest(body)}\n{body}",
            "finish": f'{shell}# Caiu com erro: espera antes de religar.\n[ "$1" -gt 0 ] && '
            f"sleep {RETRY_PAUSE_S}\nexit 0\n",
            "log/run": f"{shell}mkdir -p {shlex.quote(str(self.logs / name))}\n"
            f"exec svlogd -tt {shlex.quote(str(self.logs / name))}\n",
        }

    def managed(self, name: str) -> bool:
        path = self.root / name
        try:
            if path.is_symlink() or (path / "run").is_symlink():
                return False
            text = (path / "run").read_text(encoding="utf-8")
        except (OSError, ValueError):
            return False
        head, _, rest = text.partition("\n")
        seal, _, body = rest.partition("\n")
        return head.startswith("#!") and seal == SEAL + _digest(body)

    def prepare(self, name: str, command: list[str], folder: Path) -> list[str]:
        """Confere tudo antes de gravar e devolve o comando com o caminho completo do programa."""
        self.require()
        check_name(name)
        if (self.root / name).exists() or (self.root / name).is_symlink():
            raise UserError(f"já existe um serviço chamado {name}")
        return check_command(command, folder, self._which)

    def create(self, name: str, command: list[str], folder: Path) -> None:
        """Monta ao lado e troca de nome: o supervisor nunca vê um serviço pela metade.

        Nasce parado e sem ligar sozinho.
        """
        # O runsvdir ignora pasta que começa com ponto.
        draft = Path(tempfile.mkdtemp(prefix=".ryx-", dir=self.root))
        try:
            for relative, text in self.render(name, command, folder).items():
                path = draft / relative
                path.parent.mkdir(mode=0o700, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                path.chmod(0o700)
            (draft / "down").touch()
            os.rename(draft, self.root / name)
        except OSError as exc:
            shutil.rmtree(draft, ignore_errors=True)
            raise UserError(f"não consegui cadastrar {name}: {exc.strerror}") from exc

    def check_removable(self, name: str) -> None:
        path = self.folder(name)
        if not self.managed(name):
            raise UserError(f"{name} não foi cadastrado pelo ryx, ou mudou depois; não apago")
        extra = sorted(p.name for p in path.iterdir() if p.name not in OWN_FILES)
        if extra:
            raise UserError(f"há arquivo seu na pasta de {name} ({extra[0]}); tire antes")

    def remove(self, name: str) -> None:
        """Para, tira do supervisor e apaga o cadastro. O registro em var/log/sv fica."""
        self.check_removable(name)
        if self.info(name).state in (RUNNING, FAILING):
            self.act(name, "stop")
        gone = Path(tempfile.mkdtemp(prefix=".ryx-", dir=self.root))
        self._sv("exit", name)
        os.rename(self.root / name, gone / name)
        self._sleep(0.5)
        shutil.rmtree(gone, ignore_errors=True)
