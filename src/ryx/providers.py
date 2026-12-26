"""Adaptadores de IA (ADR-0009): um contrato só, cada adaptador diz o que sabe fazer.

Regras deste arquivo:
- Nada sai do aparelho: o único endereço aceito é o loopback, por IP, e proxy é ignorado.
- Falha é falha. Não existe troca automática para outro adaptador, pago ou não.
- Texto de modelo é entrada não confiável: passa por `clean` antes da tela e por `parse_action`
  antes de virar proposta. Nada aqui executa o que o modelo escreveu.
"""

from __future__ import annotations

import http.client
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ryx.config import is_local_url
from ryx.taskqueue import KINDS, TaskError

GENERATE = "generate"  # texto livre
PROPOSE = "propose"  # uma ação tipada da lista

CONFIGURATION_REQUIRED = "CONFIGURATION_REQUIRED"
AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
UNAVAILABLE = "UNAVAILABLE"
DEGRADED = "DEGRADED"
FAILED = "FAILED"
HEALTHY = "HEALTHY"

MAX_PROMPT_BYTES = 16 * 1024
MAX_TOKENS = 1024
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


class Provider(Protocol):
    name: str
    supports: frozenset[str]

    def probe(self) -> Status: ...

    def generate(self, prompt: str, max_tokens: int) -> Reply: ...

    def propose(self, request: str) -> Reply: ...


def clean(text: str) -> str:
    """Tira o que mexe no terminal ou inverte o texto; mantém linha e tabulação."""
    return "".join(ch for ch in text if ch.isprintable() or ch in "\n\t")


def check_prompt(prompt: str, max_tokens: int = 1) -> None:
    try:
        size = len(prompt.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise ProviderError("invalid", "pedido com caractere inválido") from exc
    if not prompt.strip():
        raise ProviderError("invalid", "pedido vazio")
    if size > MAX_PROMPT_BYTES:
        raise ProviderError("too_large", f"pedido maior que {MAX_PROMPT_BYTES // 1024} KiB")
    if not 1 <= max_tokens <= MAX_TOKENS:
        raise ProviderError("invalid", f"limite de tokens: use de 1 a {MAX_TOKENS}")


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


class Rules:
    """Sem IA: reconhece `TIPO ARQUIVO`. Sempre disponível e sempre dá a mesma resposta."""

    name = "rules"
    supports = frozenset({PROPOSE})

    def probe(self) -> Status:
        return Status(HEALTHY, "regras fixas, sem modelo e sem rede")

    def generate(self, prompt: str, max_tokens: int) -> Reply:
        raise ProviderError("unsupported", "o adaptador rules não gera texto")

    def propose(self, request: str) -> Reply:
        check_prompt(request)
        kind, _, path = request.strip().partition(" ")
        if kind not in KINDS or not path.strip():
            known = ", ".join(sorted(KINDS))
            raise ProviderError("invalid", f"rules só entende 'TIPO ARQUIVO', com TIPO: {known}")
        return Reply(json.dumps({"kind": kind, "path": path.strip()}), "end")


# ---------------------------------------------------------------- llama-server local


def parse_local_url(url: str) -> tuple[str, int]:
    if not is_local_url(url):
        raise ProviderError("invalid", "ai.llama_url: use http://127.0.0.1:PORTA")
    host, _, port = url.removeprefix("http://").rstrip("/").rpartition(":")
    return host.strip("[]"), int(port)


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


_PROPOSE_PROMPT = (
    "Escolha uma tarefa para o pedido e responda só com JSON.\n"
    "checksum: calcula o SHA-256 de um arquivo.\n"
    "validate-config: confere um arquivo de configuração.\n"
    "Pedido: {request}\nJSON: "
)


class LlamaServer:
    """`llama-server` do llama.cpp, que o usuário instalou e ligou. O ryx não baixa nem inicia."""

    name = "llama"
    supports = frozenset({GENERATE, PROPOSE})

    def __init__(
        self, url: str, timeout_s: float, key: str = "", clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._url, self._timeout, self._key, self._clock = url, timeout_s, key, clock

    def _request(self, method: str, path: str, body: object, timeout: float) -> tuple[int, Any]:
        host, port = parse_local_url(self._url)
        deadline = self._clock() + timeout
        # http.client não lê HTTP_PROXY nem segue redirecionamento: o pedido fica no aparelho.
        connection = http.client.HTTPConnection(host, port, timeout=timeout)
        headers = {"Content-Type": "application/json", "Connection": "close"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        response = None
        payload = None if body is None else json.dumps(body).encode("ascii")
        try:
            connection.request(method, path, payload, headers)
            sock = connection.sock
            response = connection.getresponse()
            raw = b""
            while not response.isclosed():  # fecha sozinha ao ler o último byte
                left = deadline - self._clock()
                if left <= 0:
                    raise TimeoutError
                sock.settimeout(left)
                chunk = response.read1(64 * 1024)
                if not chunk:
                    break
                raw += chunk
                if len(raw) > MAX_REPLY_BYTES:
                    raise ProviderError("bad_response", "resposta grande demais")
            status = response.status
        except TimeoutError as exc:
            # Fechar a conexão faz o llama-server cancelar a geração.
            raise ProviderError("timeout", f"sem resposta em {timeout:g} s", True) from exc
        except ConnectionRefusedError as exc:
            why = "nenhum llama-server nesse endereço"
            raise ProviderError("unavailable", why, True) from exc
        except (OSError, http.client.HTTPException, ValueError) as exc:
            why = f"falha na conversa com o llama-server ({type(exc).__name__})"
            raise ProviderError("unavailable", why, True) from exc
        finally:
            if response is not None:  # com "Connection: close" a conexão já largou a resposta
                response.close()
            connection.close()
        try:
            return status, json.loads(raw)
        except (ValueError, RecursionError) as exc:
            if status != http.client.OK:
                return status, None
            raise ProviderError("bad_response", "resposta que não é JSON") from exc

    def _call(self, method: str, path: str, body: object, timeout: float) -> dict[str, Any]:
        status, data = self._request(method, path, body, timeout)
        if status == http.client.OK:
            if not isinstance(data, dict):
                raise ProviderError("bad_response", "resposta com formato inesperado")
            return data
        error = data.get("error") if isinstance(data, dict) else None
        kind = error.get("type") if isinstance(error, dict) else None
        if status in (http.client.UNAUTHORIZED, http.client.FORBIDDEN):
            raise ProviderError("auth", f"o llama-server exige chave: defina {KEY_VAR}")
        if status == http.client.TOO_MANY_REQUESTS:
            raise ProviderError("rate_limit", "o llama-server pediu para esperar", True)
        if status == http.client.SERVICE_UNAVAILABLE:
            raise ProviderError("loading", "o modelo ainda está carregando", True)
        if kind == "exceed_context_size_error":
            raise ProviderError("too_large", "o pedido não cabe no contexto do modelo")
        # A mensagem do servidor pode repetir o pedido, então só o código aparece.
        raise ProviderError("failed", f"o llama-server respondeu HTTP {status}", status >= 500)

    def probe(self) -> Status:
        if not self._url:
            return Status(CONFIGURATION_REQUIRED, "defina ai.llama_url, ex.: http://127.0.0.1:8080")
        states = {
            "invalid": CONFIGURATION_REQUIRED,
            "auth": AUTHENTICATION_REQUIRED,
            "loading": DEGRADED,
            "rate_limit": DEGRADED,
            "unavailable": UNAVAILABLE,
            "timeout": UNAVAILABLE,
        }
        try:
            self._call("GET", "/health", None, PROBE_TIMEOUT_S)
            props = self._call("GET", "/props", None, PROBE_TIMEOUT_S)  # este exige a chave
        except ProviderError as exc:
            return Status(states.get(exc.code, FAILED), str(exc))
        settings, name = props.get("default_generation_settings"), props.get("model_alias")
        context = _count(settings.get("n_ctx")) if isinstance(settings, dict) else None
        model = None
        if isinstance(name, str) and name:
            model = clean(name).replace("\n", " ").rsplit("/", 1)[-1][:80]
        return Status(HEALTHY, "responde; a geração só é provada ao usar", model, context)

    def _complete(self, prompt: str, max_tokens: int, extra: Mapping[str, Any]) -> Reply:
        check_prompt(prompt, max_tokens)
        if not self._url:
            raise ProviderError("invalid", "llama não configurado: defina ai.llama_url")
        body = {"prompt": prompt, "n_predict": max_tokens, "stream": False, **extra}
        data = self._call("POST", "/completion", body, self._timeout)
        text = data.get("content")
        if not isinstance(text, str):
            raise ProviderError("bad_response", "resposta sem texto")
        stop = {"eos": "end", "word": "end", "limit": "limit"}.get(
            str(data.get("stop_type")), "unknown"
        )
        used, made = _count(data.get("tokens_evaluated")), _count(data.get("tokens_predicted"))
        return Reply(clean(text), stop, used, made)

    def generate(self, prompt: str, max_tokens: int) -> Reply:
        return self._complete(prompt, max_tokens, {})

    def propose(self, request: str) -> Reply:
        check_prompt(request)
        extra = {"json_schema": action_schema(), "temperature": 0}
        reply = self._complete(_PROPOSE_PROMPT.format(request=request), 256, extra)
        if reply.stop == "limit":
            raise ProviderError("bad_response", "o modelo não terminou a proposta")
        return reply


def build(name: str, settings: Mapping[str, Any], env: Mapping[str, str]) -> Provider:
    if name == "rules":
        return Rules()
    if name == "llama":
        return LlamaServer(settings["llama_url"], settings["timeout_seconds"], env.get(KEY_VAR, ""))
    raise ProviderError("invalid", f"adaptador desconhecido: {name!r}")
