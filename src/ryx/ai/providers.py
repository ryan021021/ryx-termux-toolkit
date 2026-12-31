"""Adaptadores de IA (ADR-0009): um contrato só, cada adaptador diz o que sabe fazer.

Regras deste arquivo:
- `rules` e `llama` não saem do aparelho: o único endereço aceito é o loopback, por IP, sem proxy.
- `claude` sai do aparelho e gasta: nasce desligado, tem teto por pergunta e `external` avisa a CLI.
- `colab` sai do aparelho, para o servidor que a pessoa ligou: só HTTPS, com `external` ligado.
- `grok` sai do aparelho e gasta: só existe com a chave guardada, e tem teto diário de perguntas.
- `conta:NOME` é a conta que a pessoa ligou em `ryx accounts`: qualquer serviço que fale o protocolo
  da OpenAI, com teto diário. Se for um modelo do próprio aparelho, não sai dele.
- Falha é falha. Não existe troca automática para outro adaptador, pago ou não.
- Texto de modelo é entrada não confiável: passa por `clean` antes da tela e por `parse_action`
  antes de virar proposta. Nada aqui executa o que o modelo escreveu.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Protocol

from ryx.work.kinds import KINDS, TaskError

GENERATE = "generate"  # texto livre
PROPOSE = "propose"  # uma ação tipada da lista
CHAT = "chat"  # conversa com histórico

CONFIGURATION_REQUIRED = "CONFIGURATION_REQUIRED"
AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
UNAVAILABLE = "UNAVAILABLE"
DEGRADED = "DEGRADED"
FAILED = "FAILED"
HEALTHY = "HEALTHY"
AUTHENTICATED = "AUTHENTICATED"  # conta conectada; só usar prova o resto
DISABLED = "DISABLED"

MAX_PROMPT_BYTES = 16 * 1024
MAX_TOKENS = 1024
DEFAULT_TOKENS = 256
MAX_REPLY_BYTES = 1024 * 1024
MAX_ACTION_CHARS = 2000
PROBE_TIMEOUT_S = 5
KEY_VAR = "RYX_LLAMA_API_KEY"


class ProviderError(RuntimeError):
    """Falha com código estável. `retry` diz se repetir depois pode resolver."""

    def __init__(self, code: str, detail: str, retry: bool = False) -> None:
        super().__init__(detail)
        self.code = code
        self.retry = retry


@dataclass(frozen=True)
class Status:
    state: str
    detail: str
    model: str | None = None
    context_tokens: int | None = None


@dataclass(frozen=True)
class Reply:
    """`text` é não confiável. Contagem que o adaptador não informou fica None."""

    text: str
    stop: str  # "end" (terminou), "limit" (bateu no teto) ou "unknown"
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None  # estimativa de quem respondeu, não a fatura
    thinking: str = ""  # raciocínio, quando o servidor manda separado


class Provider(Protocol):
    name: str
    supports: frozenset[str]
    external: bool  # o pedido sai do aparelho?
    default_tokens: int
    top_tokens: int

    def probe(self) -> Status: ...

    def generate(self, prompt: str, max_tokens: int) -> Reply: ...

    def propose(self, request: str) -> Reply: ...


def clean(text: str) -> str:
    """Tira o que mexe no terminal ou inverte o texto; mantém linha e tabulação."""
    return "".join(ch for ch in text if ch.isprintable() or ch in "\n\t")


def check_prompt(prompt: str, max_tokens: int = 1, top: int = MAX_TOKENS) -> None:
    try:
        size = len(prompt.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ProviderError("invalid", "pedido com caractere inválido") from exc
    if not prompt.strip():
        raise ProviderError("invalid", "pedido vazio")
    if size > MAX_PROMPT_BYTES:
        raise ProviderError("too_large", f"pedido maior que {MAX_PROMPT_BYTES // 1024} KiB")
    if not 1 <= max_tokens <= top:
        raise ProviderError("invalid", f"limite de tokens: use de 1 a {top}")


# ---------------------------------------------------------------- ação proposta


@dataclass(frozen=True)
class Action:
    kind: str
    path: str


def action_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": sorted(KINDS)},
            "path": {"type": "string", "minLength": 1, "maxLength": 120},
        },
        "required": ["kind", "path"],
        "additionalProperties": False,
    }


def parse_action(text: str) -> Action:
    """Aceita só `{"kind", "path"}` com tipo da lista e caminho que a fila aceitaria."""
    if len(text) > MAX_ACTION_CHARS:
        raise ProviderError("bad_response", "proposta grande demais")
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise ProviderError("bad_response", "a proposta não é JSON") from exc
    if not isinstance(data, dict) or set(data) != {"kind", "path"}:
        raise ProviderError("bad_response", "a proposta precisa ter só 'kind' e 'path'")
    kind, path = data["kind"], data["path"]
    if not isinstance(kind, str) or kind not in KINDS:
        raise ProviderError("bad_response", "a proposta usa um tipo de tarefa que não existe")
    # Começo com "-" viraria opção no comando sugerido; o resto a fila já recusa.
    if not isinstance(path, str) or path.startswith("-") or not path.isprintable():
        raise ProviderError("bad_response", "a proposta traz um caminho inválido")
    try:
        checked = KINDS["checksum"].check_args({"path": path})
    except TaskError as exc:
        raise ProviderError("bad_response", "a proposta traz um caminho recusado") from exc
    return Action(kind, checked["path"])


# ---------------------------------------------------------------- regras fixas


# ---------------------------------------------------------------- llama-server local


# ---------------------------------------------------------------- modelo no Colab


# ---------------------------------------------------------------- contas da pessoa


# ---------------------------------------------------------------- Grok


# ---------------------------------------------------------------- Claude Code
