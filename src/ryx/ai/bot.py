"""O bot do Telegram: uma pessoa só, lista fechada de pedidos (ADR-0015).

- Texto livre nunca vira comando. Se a pessoa ligar a IA do bot, ele vai para o modelo escolhido, e
  a resposta volta como texto: o que o modelo escreve não aperta botão nem chama serviço.
- Quem lê e quem manda nos serviços é `panel_data.Service`, a mesma classe do painel, com simulação,
  hash do plano e `permissions.decide`.
- Mudança pede um segundo toque. A confirmação vale uma vez, por dois minutos, e só na memória: se o
  bot cair no meio, o pedido antigo não faz nada quando ele voltar.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ryx.ai import brains
from ryx.ai.providers import ProviderError
from ryx.ai.telegram import MAX_TEXT, TOKEN_RE, Telegram, TelegramError
from ryx.core.capabilities import utcnow
from ryx.core.logger import redact
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.state import save_state
from ryx.dashboard.panel_data import KNOWN_ERRORS, Service
from ryx.host import guard
from ryx.host.services import FAILING, NAME_RE, RUNNING, STOPPED, UNKNOWN, ServiceInfo
from ryx.modules import ai

VERSION = 1
CONFIRM_S = 120
MAX_PENDING = 20
PAIR_S = 300
FIRST_WAIT_S, MAX_WAIT_S = 2, 300
MAX_BUTTONS = 20  # serviços com botão; a lista em texto vai inteira
LOG_LINES = 30
WATCH_S = 60  # de quanto em quanto tempo olha os serviços
ALERT_GAP_S = 3600  # um serviço que cai sem parar gera um aviso por hora, não um por queda

STATES = {RUNNING: "no ar", STOPPED: "parado", FAILING: "caindo", UNKNOWN: "sem supervisor"}
VERBS = {
    "ligar": ("start", "Ligar"),
    "parar": ("stop", "Parar"),
    "religar": ("restart", "Religar"),
}
LABELS = {action: label for action, label in VERBS.values()}
HELP = """Comandos:
/estado: bateria, memória, disco e serviços
/servicos: lista com botões
/registro NOME: fim do registro de um serviço
/tarefas: últimas tarefas da fila
/ligar NOME, /parar NOME, /religar NOME: pedem confirmação
/limpar: esquece a conversa com a IA

Mensagem sem barra vai para a IA, se você ligou uma no Termux ou no painel.

Aviso sozinho quando um serviço cai ou volta.
Cadastrar programa novo é só no Termux, com ryx server create."""


# ---- o que fica guardado ------------------------------------------------------------------------


def secret_path(paths: Paths) -> Path:
    """Na pasta de estado: o backup do ryx leva a de configuração, e o token não pode ir junto."""
    return paths.state_dir / "bot.json"


def load(paths: Paths) -> dict[str, Any] | None:
    path = secret_path(paths)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ok = (
            data["version"] == VERSION
            and TOKEN_RE.fullmatch(data["token"])
            and type(data["owner"]) is int
            and data["owner"] > 0
            and isinstance(data["username"], str)
        )
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        ok = False
    if not ok:  # sem citar o conteúdo: tem o token
        raise UserError(f"{path} ilegível; rode de novo: ryx bot setup --apply --yes")
    return data


def save(paths: Paths, token: str, owner: int, username: str) -> None:
    save_state(
        secret_path(paths),
        {"version": VERSION, "token": token, "owner": owner, "username": username},
    )


# ---- a IA do bot --------------------------------------------------------------------------------

AI_SYSTEM = (
    "Você conversa pelo Telegram com o dono de um servidor que roda num celular Android com "
    "Termux. Responda em português do Brasil, em texto simples e curto, sem inventar. Você não vê "
    "o aparelho nem executa nada: para estado e serviços, lembre os comandos /estado e /servicos."
)
MAX_TURNS = 12
AI_DAILY, MAX_AI_DAILY = 100, 1000


def ai_path(paths: Paths) -> Path:
    return paths.state_dir / "bot-ia.json"


def load_ai(paths: Paths) -> dict[str, Any] | None:
    """Quem responde no Telegram; None se a IA do bot está desligada."""
    path = ai_path(paths)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        ok = (
            data["version"] == VERSION
            and brains.valid(data["adapter"])
            and isinstance(data["share"], bool)
            and isinstance(data["heavy"], bool)
            and type(data["daily"]) is int
            and 1 <= data["daily"] <= MAX_AI_DAILY
        )
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        ok = False
    if not ok:
        raise UserError(f"{path} ilegível; rode de novo: ryx bot brain")
    return data


def save_ai(paths: Paths, adapter: str, share: bool, heavy: bool, daily: int) -> None:
    body = {"version": VERSION, "adapter": adapter, "share": share, "heavy": heavy, "daily": daily}
    save_state(ai_path(paths), body)


# ---- de quem é a mensagem -----------------------------------------------------------------------


def private_person(message: object) -> int | None:
    """O id da pessoa, se for conversa particular dela com o bot."""
    if not isinstance(message, dict):
        return None
    chat, sender = message.get("chat"), message.get("from")
    if not isinstance(chat, dict) or not isinstance(sender, dict):
        return None
    person = sender.get("id")
    if type(person) is not int or sender.get("is_bot") is not False:
        return None
    return person if chat.get("type") == "private" and chat.get("id") == person else None


def pair(
    api: Telegram, code: str, clock: Callable[[], float] = time.monotonic, wait_s: int = 25
) -> int:
    """Espera `/start CÓDIGO` numa conversa particular e devolve quem mandou."""
    deadline, offset = clock() + PAIR_S, None
    owner = None
    while owner is None and clock() < deadline:
        for update in api.updates(offset, wait_s):
            offset = max(offset or 0, update["update_id"] + 1)
            message = update.get("message")
            person = private_person(message)
            text = message.get("text") if person else None
            if isinstance(text, str) and secrets.compare_digest(
                text.strip().encode("utf-8", "replace"), f"/start {code}".encode()
            ):
                owner = person
                break
    if owner is None:
        raise UserError("ninguém mandou o código a tempo; nada foi gravado")
    api.updates(offset, 0)  # confirma o que já foi lido, para o bot não responder ao /start
    return owner


# ---- respostas ----------------------------------------------------------------------------------


def _known(value: object, unit: str = "") -> str:
    return "desconhecido" if value is None else f"{value}{unit}"


def _service_line(item: dict[str, Any]) -> str:
    auto = "liga sozinho" if item["enabled"] else "só à mão"
    return f"{item['name']}: {STATES.get(item['state'], item['state'])} ({auto})"


Buttons = list[list[tuple[str, str]]]


class Bot:
    def __init__(
        self,
        api: Telegram,
        owner: int,
        service: Service,
        logger: logging.Logger,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        spawn: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        self._spawn = spawn or (lambda work: threading.Thread(target=work, daemon=True).start())
        self._talk: list[dict[str, str]] = []
        self._thinking = threading.Lock()  # uma resposta por vez; os comandos seguem atendendo
        self._asked = ("", 0)  # dia e quantas perguntas
        self.api, self.owner, self.service, self.logger = api, owner, service, logger
        self._clock, self._sleep = clock, sleep
        self._pending: dict[str, tuple[str, str, str, float]] = {}
        self._stranger_seen = False
        self._next_watch: float | None = None
        self._seen: dict[str, tuple[str, int | None]] = {}  # estado e pid da última olhada
        self._alerted: dict[str, float] = {}
        self._down: set[str] = set()  # avisados como fora do ar e ainda sem o aviso de volta

    # ---- laço -----------------------------------------------------------------------------------

    def run(self) -> None:
        """Só sai por sinal. Sem rede, espera cada vez mais, até 5 minutos, e tenta de novo."""
        offset, wait = None, FIRST_WAIT_S
        while True:
            try:
                updates = self.api.updates(offset)
            except TelegramError as exc:
                pause = min(exc.retry_after or wait, MAX_WAIT_S)
                if exc.code in (401, 404):  # token trocado ou apagado: insistir só gasta bateria
                    pause = MAX_WAIT_S
                self.logger.warning("bot: %s; tento de novo em %s s", exc, pause)
                self._sleep(pause)
                wait = min(wait * 2, MAX_WAIT_S)
                continue
            wait = FIRST_WAIT_S
            for update in updates:
                # Avança antes de atender: um pedido que derrube o bot não volta para sempre.
                offset = max(offset or 0, update["update_id"] + 1)
                self.handle(update)
            self.watch()

    def watch(self) -> None:
        """Avisa quando um serviço cai ou volta. O bot não religa nada: isso é do supervisor."""
        now = self._clock()
        if self._next_watch is not None and now < self._next_watch:
            return
        self._next_watch = now + WATCH_S
        if guard.alive(self.service.ctx.paths):
            return  # a guarda já avisa, com mais contexto; dois avisos iguais cansam
        try:
            items = self.service.service_states()
            for item in items:
                if item.pid not in self._own_pids():
                    self._compare(item, now)
        except KNOWN_ERRORS:
            return  # módulo desligado ou fora do Termux: não há o que olhar
        except TelegramError as exc:
            self.logger.warning("bot: não consegui avisar: %s", exc)
        except Exception as exc:
            self.logger.error("bot: não consegui olhar os serviços (%s)", type(exc).__name__)

    def _compare(self, item: ServiceInfo, now: float) -> None:
        name, before = item.name, self._seen.get(item.name)
        was_up = before is not None and before[0] == RUNNING
        text = None
        if item.state == FAILING:
            text = f"{name} caiu; o supervisor tenta religar."
        elif was_up and item.state == STOPPED:
            text = f"{name} parou."
        elif was_up and item.state == RUNNING and before != (RUNNING, item.pid):
            text = f"{name} saiu e já está de pé de novo."
        if text and now >= self._alerted.get(name, now):
            self._say(f"{text}\nVeja: /registro {name}", self._log_button(name))
            self._alerted[name] = now + ALERT_GAP_S
            if item.state != RUNNING:
                self._down.add(name)
        elif name in self._down and item.state == RUNNING and (item.seconds or 0) >= WATCH_S:
            self._say(f"{name} voltou e está de pé.")
            self._down.discard(name)
        # Depois do envio: se a rede falhar, a próxima olhada tenta avisar de novo.
        self._seen[name] = (item.state, item.pid)

    @staticmethod
    def _log_button(name: str) -> Buttons:
        return [[(f"Registro {name}", f"registro:{name}")]]

    def handle(self, update: dict[str, Any]) -> None:
        try:
            query = update.get("callback_query")
            if isinstance(query, dict):
                self._press(query)
            elif self._is_owner(update.get("message")):
                self._message(update["message"])
        except TelegramError as exc:
            self.logger.warning("bot: não consegui responder: %s", exc)
        except Exception as exc:
            # Um pedido estranho não derruba o bot; o tipo basta, o conteúdo é da pessoa.
            self.logger.error("bot: pedido falhou (%s)", type(exc).__name__)

    def _is_owner(self, message: object) -> bool:
        if private_person(message) == self.owner:
            return True
        self._stranger()
        return False

    def _stranger(self) -> None:
        if not self._stranger_seen:  # uma vez só: estranho não enche o registro
            self._stranger_seen = True
            self.logger.warning("bot: ignorei mensagem de quem não é o dono")

    # ---- pedidos --------------------------------------------------------------------------------

    def _message(self, message: dict[str, Any]) -> None:
        text = message.get("text")
        words = text.split() if isinstance(text, str) else []
        command = words[0].partition("@")[0].lower() if words else ""
        if words and not command.startswith("/") and self._ask_model(text.strip()):
            return
        self._answer(command.removeprefix("/") if command.startswith("/") else "", words[1:])

    def _press(self, query: dict[str, Any]) -> None:
        sender, message = query.get("from"), query.get("message")
        chat = message.get("chat") if isinstance(message, dict) else None
        if (
            not isinstance(sender, dict)
            or sender.get("id") != self.owner
            or not isinstance(chat, dict)
            or chat.get("id") != self.owner
        ):
            self._stranger()
            return
        data = query.get("data")
        kind, _, rest = data.partition(":") if isinstance(data, str) else ("", "", "")
        # Consome a confirmação antes de falar com a rede: dois toques não viram duas ordens.
        order = self._pending.pop(rest, None) if kind in ("sim", "nao") else None
        try:
            self.api.call("answerCallbackQuery", callback_query_id=query.get("id"))
        except TelegramError as exc:  # botão antigo: o aviso falha, a resposta segue
            self.logger.info("bot: aviso do botão falhou: %s", exc)
        if kind == "sim":
            self._confirm(order)
        elif kind == "nao":
            self._say("Cancelado: nada mudou.")
        else:
            self._answer(kind, [rest] if rest else [])

    def _answer(self, command: str, args: list[str]) -> None:
        reads = {"estado": self._state, "servicos": self._services, "tarefas": self._tasks}
        try:
            if command in reads:
                reads[command]()
            elif command == "registro":
                self._log(self._name(args))
            elif command == "limpar":
                self._talk = []
                self._say("Conversa esquecida.")
            elif command in VERBS:
                self._ask(VERBS[command][0], self._name(args))
            else:
                self._say(HELP)
        except KNOWN_ERRORS as exc:
            self._say(f"Não deu: {exc}")

    @staticmethod
    def _name(args: list[str]) -> str:
        if len(args) != 1 or not NAME_RE.fullmatch(args[0]):
            raise UserError("diga o nome de um serviço, como aparece em /servicos")
        return args[0]

    def _say(self, text: str, buttons: Buttons | None = None) -> None:
        self.api.send(self.owner, text, buttons)

    # ---- conversa com a IA ----------------------------------------------------------------------

    def _ask_model(self, text: str) -> bool:
        """False se a IA do bot está desligada: aí vale a ajuda de sempre."""
        try:
            brain = load_ai(self.service.ctx.paths)
        except UserError as exc:
            self._say(f"Não deu: {exc}")
            return True
        if brain is None:
            return False
        today = utcnow().date().isoformat()
        count = self._asked[1] if self._asked[0] == today else 0
        if count >= brain["daily"]:
            self._say(f"Cheguei ao teto de {brain['daily']} perguntas de hoje.")
            return True
        if not self._thinking.acquire(blocking=False):
            self._say("Ainda estou respondendo a anterior.")
            return True
        self._asked = (today, count + 1)
        try:
            self._spawn(lambda: self._think(brain, text))
        except BaseException:
            self._thinking.release()
            raise
        return True

    def _think(self, brain: dict[str, Any], text: str) -> None:
        try:
            talk = self._talk  # /limpar troca a lista; resposta de conversa apagada não entra
            sent = [*talk, {"role": "user", "content": text}]
            try:
                ctx, flags = self.service.settings()
                if not flags.get("ai", False):
                    raise UserError("módulo ai desligado em modules.toml")
                env, share, heavy = os.environ, brain["share"], brain["heavy"]
                found = ai.converse(ctx, brain["adapter"], sent, env, share, heavy, AI_SYSTEM)
            except (*KNOWN_ERRORS, ProviderError, OSError) as exc:
                self._say(f"Não deu: {exc}")
                return
            answer = found.text.strip()
            talk += [sent[-1], {"role": "assistant", "content": answer}]
            del talk[: -2 * MAX_TURNS]
            self._say(redact(answer))
        except TelegramError as exc:
            self.logger.warning("bot: não consegui responder: %s", exc)
        except Exception as exc:
            self.logger.error("bot: a IA falhou (%s)", type(exc).__name__)
        finally:
            self._thinking.release()

    # ---- leituras -------------------------------------------------------------------------------

    def _section(self, name: str) -> dict[str, Any]:
        found = self.service.snapshot()[name]
        if found["status"] != "ok":
            raise UserError(found["detail"])
        return found

    @staticmethod
    def _no_services(server: dict[str, Any]) -> str | None:
        """Por que não há serviço para mostrar, ou None se há."""
        if server["status"] != "ok":
            return str(server["detail"])
        if not server["supported"]:
            return "serviços só existem no Termux"
        if not server["installed"]:
            return "falta o supervisor; no Termux: pkg install termux-services"
        return None

    def _items(self) -> list[dict[str, Any]]:
        server = self.service.snapshot()["server"]
        problem = self._no_services(server)
        if problem:
            raise UserError(problem)
        return server["services"]

    def _state(self) -> None:
        found = self.service.snapshot()
        lines = []
        node, server = found["node"], found["server"]
        if node["status"] == "ok":
            plugged = {True: ", na tomada", False: ", fora da tomada"}.get(node["charging"], "")
            lines += [
                f"Bateria: {_known(node['battery_percent'], '%')}{plugged}",
                f"Temperatura: {_known(node['temperature_c'], ' °C')}",
                f"Memória livre: {_known(node['mem_available_mb'], ' MB')}",
                f"Disco livre: {_known(node['disk_free_mb'], ' MB')}",
            ]
        else:
            lines.append(f"Aparelho: {node['detail']}")
        if server["status"] == "ok":
            up = server["uptime_s"]
            hours = None if up is None else f"{up // 3600} h {up % 3600 // 60} min"
            lines.append(f"Ligado há: {_known(hours)}")
        problem = self._no_services(server)
        if problem:
            lines.append(f"Serviços: {problem}")
        else:
            items = server["services"]
            running = sum(item["state"] == RUNNING for item in items)
            lines.append(f"Serviços no ar: {running} de {len(items)}")
            lines += [f"- {_service_line(x)}" for x in items if x["state"] == FAILING]
        self._say("\n".join(lines), [[("Serviços", "servicos"), ("Tarefas", "tarefas")]])

    def _services(self) -> None:
        items = self._items()
        if not items:
            self._say("Nenhum serviço cadastrado. No Termux: ryx server create --help")
            return
        buttons: Buttons = []
        for item in items[:MAX_BUTTONS]:
            name, row = item["name"], []
            if not self._is_self(item):
                verbs = ("parar", "religar") if item["state"] == RUNNING else ("ligar",)
                row = [(f"{VERBS[verb][1]} {name}", f"{verb}:{name}") for verb in verbs]
            buttons.append([*row, (f"Registro {name}", f"registro:{name}")])
        self._say("\n".join(_service_line(item) for item in items), buttons)

    def _tasks(self) -> None:
        found = self._section("tasks")
        lines = [f"{found['total']} na fila e no histórico"]
        for task in found["items"][:10]:
            error = f": {task['error']}" if task["error"] else ""
            lines.append(f"{task['id'][:8]} {task['kind']} {task['state']}{error}")
        self._say("\n".join(lines) if found["total"] else "Nenhuma tarefa.")

    def _log(self, name: str) -> None:
        found = self.service.service_log(name)
        if not found["exists"]:
            self._say(f"{name} ainda não gravou registro.")
            return
        text = "\n".join(found["lines"][-LOG_LINES:])
        self._say(text[-MAX_TEXT:] or f"O registro de {name} está vazio.")  # o fim é o que importa

    # ---- mudanças -------------------------------------------------------------------------------

    @staticmethod
    def _own_pids() -> tuple[int, int]:
        return os.getpid(), os.getppid()  # o pai, se um script abriu o ryx

    def _is_self(self, item: dict[str, Any]) -> bool:
        return item["pid"] in self._own_pids()

    def _ask(self, action: str, name: str) -> None:
        # Pelo Telegram, parar o próprio bot seria um caminho sem volta.
        if any(self._is_self(x) for x in self._items() if x["name"] == name):
            raise UserError("esse serviço sou eu; para me parar, use o Termux ou o painel")
        found = self.service.service_action(name, action, None)
        now = self._clock()
        self._pending = {k: v for k, v in self._pending.items() if v[3] > now}
        while len(self._pending) >= MAX_PENDING:
            del self._pending[next(iter(self._pending))]
        key = secrets.token_hex(8)
        self._pending[key] = (name, action, found["plan"], now + CONFIRM_S)
        warning = f"\nAtenção: {found['warning']}." if found["warning"] else ""
        self._say(
            f"{LABELS[action]} {name}?{warning}\nVale por {CONFIRM_S // 60} minutos.",
            [[(f"Sim, {LABELS[action].lower()}", f"sim:{key}"), ("Não", f"nao:{key}")]],
        )

    def _confirm(self, order: tuple[str, str, str, float] | None) -> None:
        if order is None or order[3] <= self._clock():
            self._say("Essa confirmação venceu ou já foi usada: nada mudou. Peça de novo.")
            return
        name, action, plan, _ = order
        try:
            found = self.service.service_action(name, action, plan)
        except KNOWN_ERRORS as exc:
            self._say(f"Não deu: {exc}")
            return
        self._seen.pop(name, None)  # foi o dono: não é queda para avisar
        self._down.discard(name)
        self.logger.info("bot: %s %s a pedido do dono", action, name)
        self._say("\n".join(found["lines"]))
