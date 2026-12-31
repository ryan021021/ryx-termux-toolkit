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

import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from typing import Any, Protocol
from urllib.parse import urlencode, urlsplit

from ryx.ai import accounts
from ryx.ai import grok as xai
from ryx.ai.colab import MAX_REPLY_TOKENS, Settings
from ryx.core.config import is_local_url
from ryx.work.taskqueue import KINDS, TaskError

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


class Rules:
    """Sem IA: reconhece `TIPO ARQUIVO`. Sempre disponível e sempre dá a mesma resposta."""

    name = "rules"
    supports = frozenset({PROPOSE})
    external = False
    default_tokens = DEFAULT_TOKENS
    top_tokens = MAX_TOKENS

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


def _money(value: object) -> float | None:
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return float(value) if number and 0 <= value < 1e6 else None  # type: ignore[arg-type,operator]


_PROPOSE_RULES = (
    "Escolha uma tarefa para o pedido e responda só com JSON.\n"
    "checksum: calcula o SHA-256 de um arquivo.\n"
    "validate-config: confere um arquivo de configuração.\n"
)
_PROPOSE_PROMPT = _PROPOSE_RULES + "Pedido: {request}\nJSON: "


class LlamaServer:
    """`llama-server` do llama.cpp, que o usuário instalou e ligou. O ryx não baixa nem inicia."""

    name = "llama"
    supports = frozenset({GENERATE, PROPOSE})
    external = False
    default_tokens = DEFAULT_TOKENS
    top_tokens = MAX_TOKENS
    who = "llama-server"
    auth_hint = f"o llama-server exige chave: defina {KEY_VAR}"
    down_hint = ""
    missing_hint = ""
    max_reply = MAX_REPLY_BYTES
    form = False  # o login dos serviços pede formulário, não JSON

    def __init__(
        self, url: str, timeout_s: float, key: str = "", clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._url, self._timeout, self._key, self._clock = url, timeout_s, key, clock

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        host, port = parse_local_url(self._url)
        return http.client.HTTPConnection(host, port, timeout=timeout)

    def _request(self, method: str, path: str, body: object, timeout: float) -> tuple[int, Any]:
        deadline = self._clock() + timeout
        expired = threading.Event()
        guard: threading.Timer | None = None
        # http.client não lê HTTP_PROXY nem segue redirecionamento: o pedido só vai a este endereço.
        connection = self._connection(timeout)
        headers = {"Content-Type": "application/json", "Connection": "close", "User-Agent": "ryx"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        response = None
        payload = None if body is None else json.dumps(body).encode("ascii")
        if self.form and isinstance(body, dict):
            headers |= {"Content-Type": "application/x-www-form-urlencoded"}
            payload = urlencode(body).encode("ascii")
        try:
            connection.request(method, path, payload, headers)
            sock = connection.sock

            def cut() -> None:
                expired.set()
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)

            # O timeout do socket vale por leitura: cabeçalho que pinga passaria do prazo.
            guard = threading.Timer(max(0, deadline - self._clock()), cut)
            guard.daemon = True
            guard.start()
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
                if len(raw) > self.max_reply:
                    raise ProviderError("bad_response", "resposta grande demais")
            if expired.is_set():
                raise TimeoutError
            status = response.status
        except TimeoutError as exc:
            # Fechar a conexão faz o llama-server cancelar a geração.
            raise ProviderError("timeout", f"sem resposta em {timeout:g} s", True) from exc
        except ConnectionRefusedError as exc:
            why = f"nenhum {self.who} nesse endereço{self.down_hint}"
            raise ProviderError("unavailable", why, True) from exc
        except (OSError, http.client.HTTPException, ValueError) as exc:
            if expired.is_set():
                raise ProviderError("timeout", f"sem resposta em {timeout:g} s", True) from exc
            why = f"falha na conversa com o {self.who} ({type(exc).__name__}){self.down_hint}"
            raise ProviderError("unavailable", why, True) from exc
        finally:
            if guard is not None:
                guard.cancel()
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
            raise ProviderError("auth", self.auth_hint)
        if status == http.client.TOO_MANY_REQUESTS:
            raise ProviderError("rate_limit", f"o {self.who} pediu para esperar", True)
        if status == http.client.PAYMENT_REQUIRED:
            raise ProviderError("budget", f"a conta de {self.who} está sem crédito")
        if status == http.client.NOT_FOUND and self.missing_hint:
            raise ProviderError("failed", self.missing_hint)
        if status == http.client.SERVICE_UNAVAILABLE:
            raise ProviderError("loading", "o modelo ainda está carregando", True)
        if kind == "exceed_context_size_error":
            raise ProviderError("too_large", "o pedido não cabe no contexto do modelo")
        # A mensagem do servidor pode repetir o pedido, então só o código aparece.
        hint = self.down_hint if status >= 500 else ""
        raise ProviderError("failed", f"o {self.who} respondeu HTTP {status}{hint}", status >= 500)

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


# ---------------------------------------------------------------- modelo no Colab


SYSTEM = "Responda em português, direto e sem inventar. Se não souber, diga que não sabe."


class Colab(LlamaServer):
    """`llama-server` que a pessoa ligou num notebook do Colab, atrás de um túnel HTTPS.

    O pedido e o token saem do aparelho, só para o endereço guardado com `ryx ai colab-set`.
    """

    name = "colab"
    supports = frozenset({GENERATE, CHAT})
    external = True
    top_tokens = MAX_REPLY_TOKENS
    who = "servidor do Colab"
    auth_hint = "o servidor do Colab recusou o token: rode ryx ai colab-set"
    down_hint = "; a sessão do Colab pode ter acabado"

    def __init__(self, saved: Settings | None, timeout_s: float) -> None:
        super().__init__(saved.url if saved else "", timeout_s, saved.token if saved else "")
        self._model = saved.model if saved else ""
        self.default_tokens = saved.max_tokens if saved else DEFAULT_TOKENS

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        where = urlsplit(self._url)
        if where.scheme == "https" and where.hostname:
            return http.client.HTTPSConnection(where.hostname, where.port or 443, timeout=timeout)
        return super()._connection(timeout)

    def model(self) -> str | None:
        """O modelo que o servidor diz ter carregado, ou None se ele não disser."""
        items = self._call("GET", "/v1/models", None, PROBE_TIMEOUT_S * 3).get("data")
        first = items[0] if isinstance(items, list) and items else None
        name = first.get("id") if isinstance(first, dict) else None
        return clean(name).replace("\n", " ")[:200] if isinstance(name, str) and name else None

    def probe(self) -> Status:
        if not self._url:
            hint = "rode: ryx ai colab-set --url ENDEREÇO --apply --yes"
            return Status(CONFIGURATION_REQUIRED, hint)
        try:
            name = self.model()
        except ProviderError as exc:
            if exc.code == "auth":
                return Status(AUTHENTICATION_REQUIRED, str(exc))
            return Status(UNAVAILABLE if exc.retry else FAILED, str(exc))
        return Status(HEALTHY, "responde; o token e a geração só são provados ao usar", name)

    def chat(
        self, messages: Sequence[Mapping[str, str]], max_tokens: int, system: str = SYSTEM
    ) -> Reply:
        if not self._url:
            raise ProviderError("invalid", "colab não configurado: rode ryx ai colab-set")
        body = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, *messages],
            "max_tokens": max_tokens,
            "temperature": 0.6,
            "stream": False,
        }
        return self._read_chat(self._call("POST", "/v1/chat/completions", body, self._timeout))

    @staticmethod
    def _read_chat(data: Mapping[str, Any]) -> Reply:
        choices = data.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else None
        message = choice.get("message") if isinstance(choice, dict) else None
        if not isinstance(choice, dict) or not isinstance(message, dict):
            raise ProviderError("bad_response", "resposta com formato inesperado")
        text, thinking = message.get("content"), message.get("reasoning_content")
        stop = {"stop": "end", "length": "limit"}.get(str(choice.get("finish_reason")), "unknown")
        if not isinstance(text, str) or not text.strip():
            why = "o modelo gastou o teto pensando: aumente --max-tokens"
            raise ProviderError("bad_response", why if stop == "limit" else "resposta sem texto")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        return Reply(
            clean(text),
            stop,
            _count(usage.get("prompt_tokens")),
            _count(usage.get("completion_tokens")),
            _money(usage.get("cost")),
            thinking=clean(thinking) if isinstance(thinking, str) else "",
        )

    def generate(self, prompt: str, max_tokens: int) -> Reply:
        check_prompt(prompt, max_tokens, self.top_tokens)
        return self.chat([{"role": "user", "content": prompt}], max_tokens)

    def propose(self, request: str) -> Reply:
        raise ProviderError("unsupported", "o adaptador colab não propõe tarefa")


# ---------------------------------------------------------------- contas da pessoa


class Compat(Colab):
    """Serviço que fala o protocolo da OpenAI, com a conta que a pessoa ligou em `ryx accounts`."""

    supports = frozenset({GENERATE, CHAT})
    top_tokens = accounts.MAX_REPLY_TOKENS
    max_reply = 8 * 1024 * 1024  # a lista de modelos do OpenRouter passa de 1 MiB

    def __init__(
        self,
        account: accounts.Account,
        timeout_s: float,
        spend: Callable[[], None] = lambda: None,
        fresh: Callable[[], str] | None = None,
    ) -> None:
        LlamaServer.__init__(self, account.url, timeout_s, account.key)
        self._fresh = fresh
        found = accounts.PROVIDERS[account.provider]
        self.name, self.who = account.brain, account.name
        self.external = not account.local
        self.default_tokens, self._model = account.max_tokens, account.model
        self._field, self._spend = found.limit_field, spend
        self._prefix = urlsplit(account.url).path
        self.auth_hint = f"a conta {account.name} foi recusada: ligue de novo em ryx accounts"
        self.missing_hint = f"a conta {account.name} não tem esse modelo ou endereço"
        self.down_hint = "; o programa do modelo está ligado?" if account.local else ""

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        where = urlsplit(self._url)
        secure = where.scheme == "https"
        kind = http.client.HTTPSConnection if secure else http.client.HTTPConnection
        return kind(where.hostname or "", where.port, timeout=timeout)

    def _call(self, method: str, path: str, body: object, timeout: float) -> dict[str, Any]:
        if self._fresh is not None:  # chave que vence logo: um bot fica dias com esta conta aberta
            self._key = self._fresh()
        return super()._call(method, path, body, timeout)

    def models(self) -> list[dict[str, Any]]:
        return accounts.read_models(
            self._call("GET", f"{self._prefix}/models", None, PROBE_TIMEOUT_S * 4).get("data")
        )

    def probe(self) -> Status:
        """Lista os modelos: em quase todo serviço isso prova a chave, sem gerar nada."""
        try:
            found = self.models()
        except ProviderError as exc:
            if exc.code == "auth":
                return Status(AUTHENTICATION_REQUIRED, str(exc))
            return Status(UNAVAILABLE if exc.retry else FAILED, str(exc))
        if found and self._model not in {item["id"] for item in found}:
            return Status(DEGRADED, f"responde, mas não lista o modelo {self._model}")
        return Status(HEALTHY, "responde; a geração só é provada ao usar", self._model)

    def chat(
        self, messages: Sequence[Mapping[str, str]], max_tokens: int, system: str = SYSTEM
    ) -> Reply:
        self._spend()
        body = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, *messages],
            self._field: max_tokens,
            "stream": False,
        }
        path = f"{self._prefix}/chat/completions"
        return self._read_chat(self._call("POST", path, body, self._timeout))

    def propose(self, request: str) -> Reply:
        raise ProviderError("unsupported", f"{self.name} não propõe tarefa")

    def trade_code(self, body: Mapping[str, str]) -> str:
        """Fim do login direto: troca o código, que vale uma vez, pela chave da pessoa."""
        try:
            data = self._call("POST", f"{self._prefix}/auth/keys", dict(body), PROBE_TIMEOUT_S * 4)
        except ProviderError as exc:
            if exc.code == "auth" or not exc.retry:
                why = "o código venceu ou já foi usado: entre de novo"
                raise ProviderError("auth", why) from exc
            raise
        key = data.get("key")
        if not isinstance(key, str) or not accounts.KEY_RE.fullmatch(key):
            raise ProviderError("bad_response", "o serviço não devolveu a chave")
        return key


# ---------------------------------------------------------------- Grok


TICKS_PER_USD = 10_000_000_000


class Grok(LlamaServer):
    """API da xAI, com a chave que a pessoa guardou. `spend` conta e barra antes de cada pedido."""

    name = "grok"
    supports = frozenset({GENERATE, CHAT})
    external = True
    top_tokens = xai.MAX_REPLY_TOKENS
    who = "Grok"
    auth_hint = "a xAI recusou a chave: rode ryx ai grok-set"

    def __init__(
        self,
        saved: xai.Settings | None,
        timeout_s: float,
        spend: Callable[[], None] = lambda: None,
        url: str = xai.URL,
    ) -> None:
        super().__init__(url if saved else "", timeout_s, saved.key if saved else "")
        self._model = saved.model if saved else ""
        self._spend = spend
        self.default_tokens = saved.max_tokens if saved else DEFAULT_TOKENS

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        where = urlsplit(self._url)
        if where.scheme == "https" and where.hostname:
            return http.client.HTTPSConnection(where.hostname, where.port or 443, timeout=timeout)
        return super()._connection(timeout)

    def probe(self) -> Status:
        """Lista os modelos da chave: prova a chave sem gerar nada."""
        if not self._url:
            hint = "gasta a sua conta da xAI; ligue com: ryx ai grok-set --apply --yes"
            return Status(CONFIGURATION_REQUIRED, hint)
        try:
            items = self._call("GET", "/v1/models", None, PROBE_TIMEOUT_S * 3).get("data")
        except ProviderError as exc:
            if exc.code == "auth":
                return Status(AUTHENTICATION_REQUIRED, str(exc))
            return Status(UNAVAILABLE if exc.retry else FAILED, str(exc))
        names = [x.get("id") for x in items if isinstance(x, dict)] if type(items) is list else []
        if names and self._model not in names:
            return Status(DEGRADED, f"a chave vale, mas a xAI não lista o modelo {self._model}")
        return Status(HEALTHY, "a chave vale; a geração só é provada ao usar", self._model)

    def chat(
        self, messages: Sequence[Mapping[str, str]], max_tokens: int, system: str = SYSTEM
    ) -> Reply:
        if not self._url:
            raise ProviderError("invalid", "grok não configurado: rode ryx ai grok-set")
        self._spend()
        body = {
            "model": self._model,
            "instructions": system,
            "input": [{"role": item["role"], "content": item["content"]} for item in messages],
            "max_output_tokens": max_tokens,
            "store": False,  # a xAI não guarda a conversa para depois
        }
        data = self._call("POST", "/v1/responses", body, self._timeout)
        output = data.get("output")
        parts = []
        for item in output if isinstance(output, list) else []:
            content = item.get("content") if isinstance(item, dict) else None
            if not isinstance(content, list) or item.get("type") != "message":
                continue
            parts += [x.get("text") for x in content if isinstance(x, dict)]
        text = "\n".join(part for part in parts if isinstance(part, str)).strip()
        stop = {"completed": "end", "incomplete": "limit"}.get(str(data.get("status")), "unknown")
        if not text:
            why = "o modelo gastou o teto pensando: aumente --max-tokens"
            raise ProviderError("bad_response", why if stop == "limit" else "resposta sem texto")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        ticks = _count(usage.get("cost_in_usd_ticks"))
        return Reply(
            clean(text),
            stop,
            _count(usage.get("input_tokens", usage.get("prompt_tokens"))),
            _count(usage.get("output_tokens", usage.get("completion_tokens"))),
            None if ticks is None else ticks / TICKS_PER_USD,
        )

    def generate(self, prompt: str, max_tokens: int) -> Reply:
        check_prompt(prompt, max_tokens, self.top_tokens)
        return self.chat([{"role": "user", "content": prompt}], max_tokens)

    def propose(self, request: str) -> Reply:
        raise ProviderError("unsupported", "o adaptador grok não propõe tarefa")


# ---------------------------------------------------------------- Claude Code


def _stop_group(process: subprocess.Popen[bytes]) -> None:
    """Encerra o processo e os filhos dele, que seguiriam gastando depois do prazo ou do Ctrl-C."""
    if hasattr(os, "killpg"):
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
    process.kill()


class ClaudeCode:
    """Claude Code (`claude -p`), com a conta que a pessoa já conectou. Só texto: sem ferramentas.

    `--safe-mode` desliga hooks, plugins, CLAUDE.md e MCP da pessoa; `--tools ""` tira as
    ferramentas embutidas; a pasta de trabalho é vazia e a sessão não é gravada.
    """

    name = "claude"
    supports = frozenset({GENERATE, PROPOSE})
    external = True
    default_tokens = DEFAULT_TOKENS
    top_tokens = MAX_TOKENS

    def __init__(self, max_usd: float, timeout_s: float, env: Mapping[str, str]) -> None:
        # Quatro casas, sempre para baixo: o teto mandado nunca passa do pedido nem vira 0 calado.
        limit = Decimal(str(max_usd)).quantize(Decimal("0.0001"), ROUND_DOWN)
        self._max_usd, self._timeout = limit, timeout_s
        self._env = {name: value for name, value in env.items() if name != KEY_VAR}

    def _run(self, args: list[str], text: str, timeout: float) -> tuple[int, Any]:
        binary = shutil.which("claude", path=self._env.get("PATH", os.defpath))
        if binary is None:
            raise ProviderError("unavailable", "Claude Code não instalado")
        try:
            with (
                tempfile.TemporaryDirectory(prefix="ryx-ai-") as empty,
                subprocess.Popen(  # noqa: S603
                    [binary, *args],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=self._env,
                    cwd=empty,
                    start_new_session=True,  # grupo próprio, para encerrar os filhos junto
                ) as process,
            ):
                try:
                    stdout, _ = process.communicate(text.encode("utf-8"), timeout)
                except BaseException:
                    _stop_group(process)
                    raise
        except subprocess.TimeoutExpired as exc:
            why = f"sem resposta em {timeout:g} s (o que já foi gerado pode ter custado)"
            raise ProviderError("timeout", why) from exc
        except OSError as exc:
            why = f"não consegui rodar o Claude Code ({type(exc).__name__})"
            raise ProviderError("unavailable", why) from exc
        try:
            if len(stdout) > MAX_REPLY_BYTES:
                raise ValueError
            return process.returncode, json.loads(stdout)
        except (ValueError, RecursionError) as exc:
            why = f"o Claude Code não respondeu em JSON (saída {process.returncode})"
            raise ProviderError("bad_response", why) from exc

    def probe(self) -> Status:
        """Não faz pergunta nenhuma, então não gasta."""
        if self._max_usd <= 0:
            why = "gasta a sua conta; ligue com ai.claude_max_usd (mínimo 0.0001)"
            return Status(DISABLED, why)
        try:
            _code, data = self._run(["auth", "status", "--json"], "", PROBE_TIMEOUT_S * 3)
        except ProviderError as exc:
            missing = exc.code in ("unavailable", "timeout")
            return Status(UNAVAILABLE if missing else FAILED, str(exc))
        if not isinstance(data, dict) or data.get("loggedIn") is not True:
            return Status(AUTHENTICATION_REQUIRED, "entre na conta com: claude auth login")
        # Só o método: o resto da resposta pode trazer dados da conta.
        method = clean(str(data.get("authMethod")))[:40].replace("\n", " ")
        return Status(AUTHENTICATED, f"conta conectada ({method}); o uso só é provado ao usar")

    def _ask(self, system: str, text: str, extra: list[str]) -> dict[str, Any]:
        check_prompt(text)
        if self._max_usd <= 0:
            raise ProviderError("disabled", "claude está desligado: defina ai.claude_max_usd")
        args = ["-p", "--output-format", "json", "--safe-mode", "--strict-mcp-config"]
        args += ["--tools", "", "--no-session-persistence", "--system-prompt", system]
        args += ["--max-budget-usd", f"{self._max_usd:f}", *extra]
        code, data = self._run(args, text, self._timeout)
        if not isinstance(data, dict):
            raise ProviderError("bad_response", "resposta com formato inesperado")
        # `subtype` fica "success" até em erro de API: quem manda é `is_error`.
        if code == 0 and data.get("is_error") is False and data.get("subtype") == "success":
            return data
        if data.get("subtype") == "error_max_budget_usd":
            raise ProviderError("budget", "parou no teto de gasto (ai.claude_max_usd)")
        status = _count(data.get("api_error_status"))
        if status in (http.client.UNAUTHORIZED, http.client.FORBIDDEN):
            raise ProviderError("auth", "a conta foi recusada: rode claude auth login")
        if status == http.client.TOO_MANY_REQUESTS:
            raise ProviderError("rate_limit", "limite de uso da conta atingido", True)
        # O texto do erro pode repetir o pedido ou dados da conta, então só o código aparece.
        why = f"o Claude Code falhou (saída {code}, HTTP {status or 'não informado'})"
        raise ProviderError("failed", why, status is not None and status >= 500)

    @staticmethod
    def _reply(data: Mapping[str, Any], text: str) -> Reply:
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        parts = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
        read = [_count(usage.get(part)) for part in parts]
        known = [value for value in read if value is not None]
        cost = data.get("total_cost_usd")
        valid = isinstance(cost, (int, float)) and not isinstance(cost, bool) and 0 <= cost < 1e6
        stop = {"end_turn": "end", "max_tokens": "limit"}.get(
            str(data.get("stop_reason")), "unknown"
        )
        return Reply(
            clean(text),
            stop,
            sum(known) if known else None,
            _count(usage.get("output_tokens")),
            float(cost) if valid else None,
        )

    def generate(self, prompt: str, max_tokens: int, system: str = "") -> Reply:
        """`max_tokens` não se aplica: quem limita é o teto de gasto."""
        plain = "Responda ao pedido em texto simples. Você não tem ferramentas nem arquivos."
        system = f"{plain}\n{system}" if system else plain
        data = self._ask(system, prompt, [])
        text = data.get("result")
        if not isinstance(text, str) or not text.strip():
            raise ProviderError("bad_response", "resposta sem texto")
        return self._reply(data, text)

    def propose(self, request: str) -> Reply:
        schema = json.dumps(action_schema())
        data = self._ask(_PROPOSE_RULES, request, ["--json-schema", schema])
        if not isinstance(data.get("structured_output"), dict):
            raise ProviderError("bad_response", "resposta sem a proposta")
        return self._reply(data, json.dumps(data["structured_output"]))


def build(
    name: str,
    settings: Mapping[str, Any],
    env: Mapping[str, str],
    colab: Settings | None = None,
    grok: xai.Settings | None = None,
    spend: Callable[[], None] = lambda: None,
) -> Provider:
    if name == "rules":
        return Rules()
    if name == "llama":
        return LlamaServer(settings["llama_url"], settings["timeout_seconds"], env.get(KEY_VAR, ""))
    if name == "colab":
        return Colab(colab, settings["timeout_seconds"])
    if name == "claude":
        return ClaudeCode(settings["claude_max_usd"], settings["timeout_seconds"], env)
    if name == "grok":
        return Grok(grok, settings["timeout_seconds"], spend)
    raise ProviderError("invalid", f"adaptador desconhecido: {name!r}")
