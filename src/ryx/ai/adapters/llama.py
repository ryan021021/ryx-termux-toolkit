"""llama-server (llama.cpp) neste aparelho ou num par, pela API compatível com a da OpenAI."""

from __future__ import annotations

import http.client
import json
import socket
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import Any
from urllib.parse import urlencode

from ryx.ai.providers import (
    AUTHENTICATION_REQUIRED,
    CONFIGURATION_REQUIRED,
    DEFAULT_TOKENS,
    DEGRADED,
    FAILED,
    GENERATE,
    HEALTHY,
    KEY_VAR,
    MAX_REPLY_BYTES,
    MAX_TOKENS,
    PROBE_TIMEOUT_S,
    PROPOSE,
    UNAVAILABLE,
    ProviderError,
    Reply,
    Status,
    action_schema,
    check_prompt,
    clean,
)
from ryx.core.config import is_local_url


def parse_local_url(url: str) -> tuple[str, int]:
    if not is_local_url(url):
        raise ProviderError("invalid", "ai.llama_url: use http://127.0.0.1:PORTA")
    host, _, port = url.removeprefix("http://").rstrip("/").rpartition(":")
    return host.strip("[]"), int(port)


def count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


PROPOSE_RULES = (
    "Escolha uma tarefa para o pedido e responda só com JSON.\n"
    "checksum: calcula o SHA-256 de um arquivo.\n"
    "validate-config: confere um arquivo de configuração.\n"
)
_PROPOSE_PROMPT = PROPOSE_RULES + "Pedido: {request}\nJSON: "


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
        context = count(settings.get("n_ctx")) if isinstance(settings, dict) else None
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
        used, made = count(data.get("tokens_evaluated")), count(data.get("tokens_predicted"))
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
