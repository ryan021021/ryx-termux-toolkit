"""O bot do Telegram: uma pessoa só, lista fechada de pedidos (ADR-0015).

- Texto livre nunca vira comando. Se a pessoa ligar a IA do bot, ele vai para o modelo escolhido, e
  a resposta volta como texto: o que o modelo escreve não aperta botão nem chama serviço.
- Quem lê e quem manda nos serviços é `dashboard.service.Service`, a mesma classe do painel, com
  simulação, hash do plano e `permissions.decide`.
- Mudança pede um segundo toque. A confirmação vale uma vez, por dois minutos, e só na memória: se o
  bot cair no meio, o pedido antigo não faz nada quando ele voltar.
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ryx.ai import brains
from ryx.ai.telegram import TOKEN_RE, Telegram
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.state import save_state

VERSION = 1
PAIR_S = 300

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
