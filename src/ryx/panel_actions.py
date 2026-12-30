"""As ações do painel (ADR-0012): cada uma é um comando do `ryx` desta lista, e nada fora dela.

- O navegador manda o nome da ação e os campos, nunca um comando. Campo é escolha conferida aqui ou
  texto que não começa com `-`, então não vira opção.
- Quem decide e quem faz é a CLI, num processo à parte: a mesma simulação, a mesma recusa.
- Ação que grava roda primeiro sem `--apply`; o plano que volta vale só para aquele comando e, se a
  simulação sair diferente na hora de confirmar, nada é feito.
- Fica só na CLI o que pede segredo, cadastra programa ou autoriza aparelho novo.
"""

from __future__ import annotations

import os
import re
import secrets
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
from ryx import agents, dispatch, mesh, mesh_tasks, store
from ryx.backup import list_backups
from ryx.modules import UserError, automation
from ryx.permissions import Plan
from ryx.registry import Context
from ryx.taskqueue import KINDS

MAX_LINES = 600
MAX_LINE_CHARS = 2000
KEPT_JOBS = 20
MAX_READING = 3
GRACE_S = 5
TEXT_RE = re.compile(r"(?!-)[^\x00-\x1f\x7f]{1,200}")
SHAPES = {
    "text": TEXT_RE,
    "long": re.compile(r"(?!-)[^\x00-\x1f\x7f]{1,1000}"),
    "task": re.compile(r"[0-9a-f]{12}"),
    "agent": agents.NAME_RE,
    "package": store.PACKAGE_RE,
}
YES_NO = [("nao", "Não"), ("sim", "Sim, libero")]
BRAINS = {
    "grok": "Grok, da xAI (cobra por uso)",
    "claude": "Claude Code (usa a sua conta)",
    "colab": "Seu Google Colab",
    "llama": "Modelo neste celular",
}

RUNNING, DONE, FAILED, STOPPED = "RUNNING", "DONE", "FAILED", "STOPPED"


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    source: str  # de onde vêm as escolhas; os de `SHAPES` são digitados
    start: str = ""  # o que já vem escrito


@dataclass(frozen=True)
class Action:
    id: str
    group: str
    module: str | None
    title: str
    about: str
    argv: tuple[str, ...]
    fields: tuple[Field, ...] = ()
    writes: bool = False
    danger: bool = False
    volatile: bool = False  # a simulação traz medidas, que mudam a cada leitura
    listed: bool = True
    timeout_s: int = 120


PEER = Field("peer", "Aparelho", "peers")
REMOTE = Field("kind", "Tipo de tarefa", "remote")
FILE = Field("path", "Arquivo da pasta de config", "text", "config.toml")
AGENT = Field("name", "Agente", "agents")
BRAIN = Field("brain", "Quem responde", "brains")
ALLOW = Field("allow", "Pode sair do aparelho, ou rodar modelo pesado aqui?", "yesno")
EVERY = Field("every", "De quanto em quanto tempo", "every")
TELEGRAM = Field("telegram", "Mandar a resposta no seu Telegram?", "yesno")

_ALL = (
    Action("doctor", "Manutenção", "diagnostics", "Diagnóstico completo",
           "Confere ambiente, disco, memória, config e processos.", ("doctor",)),
    Action("backup.create", "Manutenção", None, "Fazer backup",
           "Guarda a config e o estado do ryx num arquivo com soma de verificação.",
           ("backup", "create"), writes=True, timeout_s=600),
    Action("backup.verify", "Manutenção", None, "Conferir um backup",
           "Relê o arquivo inteiro e compara cada soma.", ("backup", "verify", "{archive}"),
           (Field("archive", "Backup", "backups"),), timeout_s=600),
    Action("backup.prune", "Manutenção", None, "Apagar backups antigos",
           "Fica só com os mais novos, na quantidade da config.", ("backup", "prune"),
           writes=True, danger=True),
    Action("automation.run", "Manutenção", "automation", "Rodar uma rotina",
           "Roda agora, com os limites de tempo e de bateria da rotina.",
           ("automation", "run", "{routine}"), (Field("routine", "Rotina", "routines"),),
           writes=True, timeout_s=900),
    Action("packages.check", "Manutenção", "packages", "Conferir pacotes",
           "Diz o que falta dos pacotes recomendados.", ("packages", "check")),
    Action("packages.install", "Manutenção", "packages", "Instalar o que falta",
           "Baixa da internet os pacotes recomendados que faltam.", ("packages", "install"),
           writes=True, timeout_s=1900),
    Action("shell.install", "Manutenção", "shell", "Instalar atalhos no terminal",
           "Põe o prompt e os atalhos do ryx no .bashrc e no .zshrc.", ("shell", "install"),
           writes=True),
    Action("shell.uninstall", "Manutenção", "shell", "Tirar os atalhos do terminal",
           "Remove só o bloco que o ryx escreveu.", ("shell", "uninstall"),
           writes=True, danger=True),
    Action("server.status", "Servidor", "server", "Conferir o servidor",
           "Olha sshd, serviços, início com o aparelho e wake-lock.", ("server", "status")),
    Action("server.setup", "Servidor", "server", "Preparar o acesso por SSH",
           "Deixa o SSH só com chave e o sshd sempre de pé.", ("server", "setup"),
           writes=True, danger=True),
    Action("server.boot.install", "Servidor", "server", "Ligar junto com o celular",
           "Sobe os serviços quando o Android liga. Precisa do Termux:Boot.",
           ("server", "boot", "install"), writes=True),
    Action("server.boot.remove", "Servidor", "server", "Não ligar junto com o celular",
           "Tira o script de início do servidor.", ("server", "boot", "remove"),
           writes=True, danger=True),
    Action("tasks.submit", "Tarefas", "tasks", "Criar tarefa",
           "Põe na fila uma conferência de arquivo.", ("tasks", "submit", "{kind}", "{path}"),
           (Field("kind", "Tipo", "kinds"), FILE), writes=True),
    Action("tasks.run", "Tarefas", "tasks", "Rodar a fila",
           "Recupera o que foi interrompido e roda tudo o que está esperando.", ("tasks", "run"),
           writes=True, timeout_s=1800),
    Action("tasks.show", "Tarefas", "tasks", "Ver uma tarefa", "Histórico e resultado.",
           ("tasks", "show", "{task}"), (Field("task", "Tarefa", "task"),), listed=False),
    Action("automation.boot.install", "Tarefas", "automation", "Rodar a fila ao ligar",
           "Roda a fila uma vez quando o Android liga. Só no perfil de trabalho.",
           ("automation", "boot", "install"), writes=True),
    Action("automation.boot.remove", "Tarefas", "automation", "Não rodar a fila ao ligar",
           "Tira o script de início da fila.", ("automation", "boot", "remove"),
           writes=True, danger=True),
    Action("scheduler.explain", "Tarefas", "scheduler", "Onde esta tarefa rodaria?",
           "Compara os aparelhos e diz qual seria escolhido e por quê.",
           ("scheduler", "explain", "{kind}"), (Field("kind", "Tipo", "portable"),)),
    Action("scheduler.run", "Tarefas", "scheduler", "Rodar no melhor aparelho",
           "Escolhe entre este e os pareados e roda lá.", ("scheduler", "run", "{kind}", "{path}"),
           (Field("kind", "Tipo", "portable"), FILE), writes=True, volatile=True, timeout_s=300),
    Action("node.init", "Mesh", "node", "Criar a identidade deste aparelho",
           "Gera a chave que os outros vão conferir.", ("node", "init"), writes=True),
    Action("node.identity", "Mesh", "node", "Ver a identidade",
           "Mostra id, chave pública e impressão digital, para parear.", ("node", "identity")),
    Action("node.check", "Mesh", "node", "Medir quem está no ar",
           "Chama cada aparelho pareado e anota quem respondeu.", ("node", "check"),
           timeout_s=300),
    Action("node.diag", "Mesh", "node", "Por que um aparelho não responde?",
           "Diz em que ponto a conexão para.", ("node", "diag", "{peer}"), (PEER,)),
    Action("node.submit", "Mesh", "node", "Mandar tarefa a um aparelho",
           "Pede a tarefa e guarda o resultado aqui.",
           ("node", "submit", "{peer}", "{kind}", "{path}"), (PEER, REMOTE, FILE),
           writes=True, timeout_s=300),
    Action("node.sync", "Mesh", "node", "Reenviar pedidos pendentes",
           "Tenta de novo o que não chegou.", ("node", "sync"), writes=True, timeout_s=300),
    Action("node.grant", "Mesh", "node", "Deixar um aparelho rodar aqui",
           "Libera um tipo de tarefa para ele neste celular.",
           ("node", "grant", "{peer}", "{kind}"), (PEER, REMOTE), writes=True, danger=True),
    Action("node.deny", "Mesh", "node", "Tirar uma liberação",
           "Ele deixa de rodar esse tipo de tarefa aqui.", ("node", "deny", "{peer}", "{kind}"),
           (PEER, REMOTE), writes=True),
    Action("node.revoke", "Mesh", "node", "Revogar um aparelho",
           "Tira a chave dele: não entra mais.", ("node", "revoke", "{peer}"), (PEER,),
           writes=True, danger=True),
    Action("ai.status", "IA", "ai", "Testar os modelos agora",
           "Pergunta a cada adaptador ligado se ele responde.", ("ai", "status")),
    Action("ai.check", "IA", "ai", "Ver as IAs instaladas",
           "Lista os programas de IA e se há chave no ambiente.", ("ai", "check")),
    Action("ai.opencode", "IA", "ai", "Apontar o OpenCode para o Colab",
           "Usa no OpenCode o modelo que você ligou no Colab.", ("ai", "opencode-sync"),
           writes=True),
    Action("bot.status", "Bots", "bot", "Ver o bot do Telegram",
           "Diz se está configurado, sem abrir conexão.", ("bot", "status")),
    Action("bot.serve", "Bots", "bot", "Pôr o bot no ar",
           "Fica de pé neste celular e volta sozinho se cair.", ("bot", "serve"), writes=True),
    Action("bot.brain", "Bots", "bot", "Dar uma IA ao bot",
           "Escolhe quem responde as suas mensagens no Telegram.",
           ("bot", "brain", "{brain}", "--allow", "{allow}"), (BRAIN, ALLOW), writes=True),
    Action("bot.off", "Bots", "bot", "Tirar a IA do bot",
           "Os comandos do bot continuam funcionando.", ("bot", "brain", "off"), writes=True),
    Action("agents.create", "Agentes", "agents", "Criar agente pronto",
           "Parte de um modelo e roda sozinho na hora marcada.",
           ("agents", "create", "{name}", "--template", "{template}", "--brain", "{brain}",
            "--every", "{every}", "--allow", "{allow}", "--telegram", "{telegram}"),
           (Field("template", "O que ele faz", "templates"), Field("name", "Nome", "agent"),
            BRAIN, EVERY, ALLOW, TELEGRAM), writes=True),
    Action("agents.custom", "Agentes", "agents", "Criar agente do seu jeito",
           "Você escreve o pedido, e ele responde na hora marcada.",
           ("agents", "create", "{name}", "--task", "{task}", "--brain", "{brain}",
            "--every", "{every}", "--allow", "{allow}", "--telegram", "{telegram}"),
           (Field("name", "Nome", "agent"), Field("task", "O pedido", "long"),
            BRAIN, EVERY, ALLOW, TELEGRAM), writes=True),
    Action("agents.once", "Agentes", "agents", "Rodar um agente agora",
           "Não espera a hora marcada. Conta no teto do dia.",
           ("agents", "once", "{name}"), (AGENT,), writes=True, timeout_s=900),
    Action("agents.pause", "Agentes", "agents", "Pausar um agente",
           "Ele deixa de rodar na hora marcada.", ("agents", "pause", "{name}"), (AGENT,),
           writes=True),
    Action("agents.resume", "Agentes", "agents", "Voltar a rodar um agente",
           "Ele volta à hora marcada.", ("agents", "resume", "{name}"), (AGENT,), writes=True),
    Action("agents.remove", "Agentes", "agents", "Apagar um agente",
           "Apaga também as respostas dele.", ("agents", "remove", "{name}"), (AGENT,),
           writes=True, danger=True),
    Action("agents.serve", "Agentes", "agents", "Pôr os agentes no ar",
           "Ficam de pé neste celular, sem depender do computador.", ("agents", "serve"),
           writes=True),
    Action("store.install", "Loja", "store", "Instalar um app",
           "Da vitrine ou qualquer pacote do Termux.", ("store", "install", "{app}"),
           (Field("app", "Nome do app ou pacote", "package"),), writes=True, timeout_s=1900),
    Action("store.serve", "Loja", "store", "Pôr um app no ar",
           "Vira serviço e abre só neste aparelho.", ("store", "serve", "{app}"),
           (Field("app", "App", "web"),), writes=True, timeout_s=300),
    Action("store.remove", "Loja", "store", "Desinstalar um app",
           "Os dados que ele gravou ficam.", ("store", "remove", "{app}"),
           (Field("app", "Nome do app ou pacote", "package"),), writes=True, danger=True,
           timeout_s=900),
    Action("app.install", "Servidor", "app", "Deixar o painel sempre no ar",
           "O painel vira serviço, para abrir pelo ícone na tela inicial.", ("app", "install"),
           writes=True),
)  # fmt: skip
ACTIONS = {action.id: action for action in _ALL}


def _choices(ctx: Context, source: str) -> list[tuple[str, str]] | None:
    """(valor, texto) de cada escolha; None quando o campo é digitado."""
    if source == "peers":
        peers = mesh.load_peers(ctx.paths)
        return [(i, peers[i]["name"]) for i in sorted(peers) if peers[i]["state"] == "AUTHORIZED"]
    if source == "backups":
        return [(p.name, p.name) for p in reversed(list_backups(ctx.paths))]
    if source in SHAPES:
        return None
    if source == "agents":
        return [(name, name) for name in agents.load(ctx.paths)]
    pairs: dict[str, list[tuple[str, str]]] = {
        "yesno": YES_NO,
        "every": list(agents.EVERY.items()),
        "brains": list(BRAINS.items()),
        "templates": [(key, item[0]) for key, item in agents.TEMPLATES.items()],
        "web": [(app.id, app.name) for app in store.APPS if app.web],
    }
    if source in pairs:
        return pairs[source]
    names: dict[str, Callable[[], Any]] = {
        "remote": mesh_tasks.remote_kinds,
        "portable": dispatch.portable_kinds,
        "kinds": lambda: KINDS,
        "routines": lambda: automation.ROUTINES,
    }
    return [(name, name) for name in sorted(names[source]())]


def catalogue(ctx: Context, flags: Mapping[str, bool]) -> list[dict[str, Any]]:
    """Só o que os módulos ligados aceitam, com as escolhas de agora."""
    found = []
    for action in _ALL:
        if not action.listed or not (action.module is None or flags.get(action.module, False)):
            continue
        fields = []
        for item in action.fields:
            options = _choices(ctx, item.source)
            fields.append(
                {
                    "name": item.name,
                    "label": item.label,
                    "start": item.start,
                    "long": item.source == "long",
                    "options": None
                    if options is None
                    else [{"value": value, "text": text} for value, text in options],
                }
            )
        found.append(
            {
                "id": action.id,
                "group": action.group,
                "title": action.title,
                "about": action.about,
                "writes": action.writes,
                "danger": action.danger,
                "fields": fields,
            }
        )
    return found


def build(
    ctx: Context, flags: Mapping[str, bool], name: str, given: Mapping[str, str]
) -> list[str]:
    """Os argumentos do comando, ou o motivo de não rodar."""
    action = ACTIONS.get(name)
    if action is None:
        raise UserError("ação desconhecida")
    if not (action.module is None or flags.get(action.module, False)):
        raise UserError(f"módulo {action.module} desligado em modules.toml")
    if set(given) != {item.name for item in action.fields}:
        raise UserError("faltou preencher um campo")
    values = {}
    for item in action.fields:
        value = given[item.name]
        options = _choices(ctx, item.source)
        shape = SHAPES.get(item.source, TEXT_RE)
        good = shape.fullmatch(value) if options is None else value in dict(options)
        if not good or value.startswith("-"):
            raise UserError(f"{item.label}: valor não aceito")
        values[item.name] = str(ctx.paths.backup_dir / value) if item.source == "backups" else value
    return [part.format(**values) if part.startswith("{") else part for part in action.argv]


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
    process: subprocess.Popen[str] | None = None

    def as_dict(self, now: float, full: bool) -> dict[str, Any]:
        found = {
            "id": self.id,
            "action": self.action.id,
            "title": self.action.title,
            "command": " ".join(["ryx", *self.argv]),
            "mode": self.mode,
            "state": self.state,
            "code": self.code,
            "plan": self.plan,
            "danger": self.action.danger,
            "seconds": int((self.ended or now) - self.started),
        }
        return {**found, "lines": list(self.lines)} if full else found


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
