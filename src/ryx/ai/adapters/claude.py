"""Claude Code já instalado e autenticado pela pessoa, num processo à parte e sem ferramentas."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import signal
import subprocess
import tempfile
from collections.abc import Mapping
from contextlib import suppress
from decimal import ROUND_DOWN, Decimal
from typing import Any

from ryx.ai.adapters.llama import PROPOSE_RULES, count
from ryx.ai.providers import (
    AUTHENTICATED,
    AUTHENTICATION_REQUIRED,
    DEFAULT_TOKENS,
    DISABLED,
    FAILED,
    GENERATE,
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
        status = count(data.get("api_error_status"))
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
        read = [count(usage.get(part)) for part in parts]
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
            count(usage.get("output_tokens")),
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
        data = self._ask(PROPOSE_RULES, request, ["--json-schema", schema])
        if not isinstance(data.get("structured_output"), dict):
            raise ProviderError("bad_response", "resposta sem a proposta")
        return self._reply(data, json.dumps(data["structured_output"]))
