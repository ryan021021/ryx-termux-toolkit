"""A conversa com a IA dentro do painel: uma por vez, só na memória, com as travas de `ryx ai ask`.

Fechar o painel apaga a conversa. O que sai do aparelho precisa da marca da pessoa a cada pergunta.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from typing import Any

from ryx.ai import brains
from ryx.ai.providers import ProviderError
from ryx.core import capabilities
from ryx.core.outcome import UserError
from ryx.core.registry import Context
from ryx.modules import ai

MAX_MESSAGES = 60


class Chat:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._messages: list[dict[str, Any]] = []
        self._busy: str | None = None
        self._turn = 0  # resposta de uma conversa que já foi apagada não volta

    def state(self) -> dict[str, Any]:
        with self._lock:
            return {"busy": self._busy, "messages": [dict(item) for item in self._messages]}

    def clear(self) -> None:
        with self._lock:
            self._turn += 1
            self._messages, self._busy = [], None

    def _say(self, role: str, text: str, adapter: str, note: str = "") -> None:
        at = capabilities.utcnow().isoformat(timespec="seconds")
        self._messages.append(
            {"role": role, "text": text, "adapter": adapter, "note": note, "at": at}
        )
        del self._messages[:-MAX_MESSAGES]

    def send(
        self,
        ctx: Context,
        env: Mapping[str, str],
        adapter: str,
        text: str,
        share: bool,
        heavy: bool,
    ) -> None:
        if adapter != "rules" and not brains.valid(adapter):
            raise UserError("IA desconhecida")
        with self._lock:
            if self._busy:
                raise UserError("espere a resposta anterior")
            history = [
                {"role": item["role"], "content": item["text"]}
                for item in self._messages
                if item["role"] in ("user", "assistant") and item["adapter"] == adapter
            ]
            self._say("user", text, adapter)
            self._busy, turn = adapter, self._turn
        history.append({"role": "user", "content": text})
        args = (ctx, env, adapter, history, share, heavy, turn)
        threading.Thread(target=self._work, args=args, daemon=True).start()

    def _work(
        self,
        ctx: Context,
        env: Mapping[str, str],
        adapter: str,
        history: list[dict[str, str]],
        share: bool,
        heavy: bool,
        turn: int,
    ) -> None:
        note = ""
        try:
            reply = ai.converse(ctx, adapter, history, env, share, heavy)
            role, text = "assistant", reply.text
            count = "" if reply.output_tokens is None else f"{reply.output_tokens} tokens"
            cut = "cortada no teto de tokens" if reply.stop == "limit" else ""
            cost = "" if reply.cost_usd is None else f"US$ {reply.cost_usd:.4f} (estimativa)"
            note = " · ".join(part for part in (count, cost, cut) if part)
        except (UserError, ProviderError, OSError) as exc:
            role, text = "error", str(exc)
        except Exception as exc:
            ctx.logger.error("painel: erro na conversa (%s)", type(exc).__name__)
            role, text = "error", "erro interno na conversa"
        with self._lock:
            if turn != self._turn:
                return
            if role == "error":  # pergunta sem resposta não entra na próxima
                self._messages[-1]["role"] = "unanswered"
            self._say(role, text, adapter, note)
            self._busy = None
