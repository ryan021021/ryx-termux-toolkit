"""As ações em andamento: cada uma roda o próprio `ryx` em outro processo e guarda o que ele diz."""

from __future__ import annotations

import os
import re
import secrets
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import ryx
from ryx.core.outcome import UserError
from ryx.core.permissions import Plan
from ryx.core.text import uncolor
from ryx.dashboard.service.actions import LOGINS, Action

MAX_LINES = 600
MAX_LINE_CHARS = 2000
KEPT_JOBS = 20
MAX_READING = 3
GRACE_S = 5
LINK_RE = re.compile(r"https://[a-z0-9.-]+/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{0,1900}")
RUNNING, DONE, FAILED, STOPPED = "RUNNING", "DONE", "FAILED", "STOPPED"


@dataclass
class Job:
    id: str
    action: Action
    argv: list[str]
    mode: str  # "read", "simulate" ou "apply"
    started: float
    state: str = RUNNING
    code: int | None = None
    plan: str | None = None
    ended: float | None = None
    lines: deque[str] = field(default_factory=lambda: deque(maxlen=MAX_LINES))
    link: str | None = None  # a página do login, inteira: a saída limpa cortaria o endereço
    process: subprocess.Popen[str] | None = None

    def as_dict(self, now: float, full: bool) -> dict[str, Any]:
        found = {
            "id": self.id,
            "action": self.action.id,
            "title": self.action.title,
            "command": shlex.join(["ryx", *self.argv]),  # dá para colar no terminal
            "mode": self.mode,
            "state": self.state,
            "code": self.code,
            "plan": self.plan,
            "danger": self.action.danger,
            "seconds": int((self.ended or now) - self.started),
        }
        if not full:
            return found
        link = self.link if self.state == RUNNING else None
        return {**found, "lines": list(self.lines), "link": link}


class Jobs:
    """Uma gravação por vez e poucas leituras ao mesmo tempo. Usado por várias threads."""

    def __init__(self, env: Mapping[str, str], home: Path) -> None:
        self._env = dict(env)
        source = str(Path(ryx.__file__).resolve().parents[1])
        others = [part for part in (self._env.get("PYTHONPATH"),) if part]
        self._env |= {
            "PYTHONPATH": os.pathsep.join([source, *others]),  # o mesmo ryx que abriu o painel
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
            "NO_COLOR": "1",
        }
        self._home = home
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}
        self._closed = False

    def digest(self, argv: list[str], seen: str) -> str:
        return Plan(f"panel.{argv[0]}", tuple(argv), seen, ryx.__version__).digest()

    def start(self, action: Action, argv: list[str], plan: str | None) -> Job:
        mode = "read" if not action.writes else "apply" if plan else "simulate"
        with self._lock:
            busy = [job for job in self._jobs.values() if job.state == RUNNING]
            if self._closed:
                raise UserError("o painel está fechando")
            if action.writes and any(job.mode != "read" for job in busy):
                raise UserError("já tem uma ação rodando: espere ela terminar")
            if len(busy) >= MAX_READING:
                raise UserError("já tem muita coisa rodando: espere uma terminar")
            job = Job(secrets.token_hex(8), action, argv, mode, time.monotonic(), plan=plan)
            self._jobs[job.id] = job
            for old in [k for k, v in self._jobs.items() if v.state != RUNNING][:-KEPT_JOBS]:
                del self._jobs[old]
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

    def _run(self, job: Job) -> None:
        try:
            code = self._work(job)
        except OSError as exc:
            job.lines.append(f"não consegui rodar: {exc}")
            code = 1
        with self._lock:
            job.code, job.ended = code, time.monotonic()
            if job.state == RUNNING:
                job.state = DONE if code == 0 else FAILED

    def _work(self, job: Job) -> int:
        if job.mode == "read":
            return self._command(job, job.argv, job.lines.append)
        seen: list[str] = []
        code = self._command(job, job.argv, seen.append)
        fresh = self.digest(job.argv, "" if job.action.volatile else "\n".join(seen))
        if job.mode == "simulate" or code != 0:
            job.lines.extend(seen)
            job.plan = fresh if code == 0 else None
            return code
        if job.plan != fresh:
            job.lines.append("algo mudou depois da simulação: nada foi feito")
            return 1
        return self._command(job, [*job.argv, "--apply", "--yes"], job.lines.append)

    def _command(self, job: Job, argv: list[str], keep: Callable[[str], None]) -> int:
        with self._lock:
            if job.state != RUNNING:  # parada entre a simulação e a gravação
                return 1
            process = subprocess.Popen(  # noqa: S603 — argumentos saem da lista fechada acima
                [sys.executable, "-P", "-m", "ryx", *argv],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=self._env,
                cwd=self._home,
                encoding="utf-8",
                errors="replace",
                start_new_session=True,
            )
            job.process = process
        guard = threading.Timer(job.action.timeout_s, self._expire, (job,))
        guard.daemon = True
        guard.start()
        try:
            with process:
                assert process.stdout is not None  # noqa: S101 — pedido acima
                while line := process.stdout.readline(MAX_LINE_CHARS):
                    keep(line.rstrip("\r\n"))
                    if job.link is None and job.action.id in LOGINS:
                        seen = LINK_RE.search(uncolor(line))
                        job.link = seen and seen[0]
                return process.wait()
        finally:
            guard.cancel()

    def _expire(self, job: Job) -> None:
        job.lines.append(f"passou de {job.action.timeout_s} s: interrompido")
        self._kill(job)

    @staticmethod
    def _signal(process: subprocess.Popen[str], hard: bool) -> None:
        with suppress(OSError):
            if hasattr(os, "killpg"):
                os.killpg(process.pid, signal.SIGKILL if hard else signal.SIGTERM)
            else:
                process.kill()

    def _kill(self, job: Job) -> None:
        """Pede para sair e só força quem não saiu: com o aviso, o ryx limpa trava e arquivo."""
        process = job.process
        if process is None or process.poll() is not None:
            return
        self._signal(process, hard=False)
        try:
            process.wait(GRACE_S)
        except subprocess.TimeoutExpired:
            self._signal(process, hard=True)

    def stop(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state != RUNNING:
                raise UserError("essa ação já terminou")
            job.state = STOPPED
            job.lines.append("parada por você")
        self._kill(job)

    def get(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise UserError("essa ação não está mais na lista")
            return job.as_dict(time.monotonic(), full=True)

    def list(self) -> list[dict[str, Any]]:
        """Da mais nova para a mais antiga, sem as linhas."""
        with self._lock:
            now = time.monotonic()
            return [job.as_dict(now, full=False) for job in reversed(self._jobs.values())]

    def close(self) -> None:
        """Fechar o painel não deixa comando órfão."""
        with self._lock:
            self._closed = True
            left = [job for job in self._jobs.values() if job.state == RUNNING]
            for job in left:
                job.state = STOPPED
        for job in left:
            self._kill(job)
