"""Configuração: padrão embutido, `default.toml`, depois o arquivo do usuário.

Chave inválida é erro.
"""

from __future__ import annotations

import copy
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ryx.core.text import printable
from ryx.work.scheduler import PROFILES

BUILTIN_DEFAULTS: dict[str, dict[str, Any]] = {
    "core": {"log_level": "info"},
    "backup": {"keep": 10},
    "shell": {"theme": "default", "rc_files": ["~/.bashrc"]},
    "packages": {"recommended": ["git", "openssh", "curl", "python", "jq", "nano"]},
    "server": {"ssh_port": 8022, "services": ["sshd"]},
    "ai": {
        "providers": ["claude", "gemini", "codex"],
        "adapter": "rules",
        "llama_url": "",
        "timeout_seconds": 120,
        "claude_max_usd": 0.0,
    },
    "worker": {"profile": "personal"},
}
AI_ADAPTERS = ("rules", "llama", "colab", "claude", "grok")
MORE_ADAPTERS_RE = re.compile(r"mesh|conta:[a-z0-9][a-z0-9_-]{0,23}")
LOCAL_URL_RE = re.compile(r"^http://(127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})/?")
LOG_LEVELS = ("debug", "info", "warning", "error")
LOG_LEVELS_TEXT = ", ".join(LOG_LEVELS)


class ConfigError(ValueError):
    """Configuração inválida; a mensagem diz o arquivo, a chave e o motivo, sem controle."""

    def __init__(self, message: str) -> None:
        super().__init__(printable(message, 4000))


@dataclass(frozen=True)
class Config:
    values: dict[str, dict[str, Any]]

    def get(self, section: str, key: str) -> Any:
        return self.values[section][key]


def is_local_url(url: str) -> bool:
    """Só loopback por IP: nome passa pelo resolvedor e pode apontar para fora."""
    match = LOCAL_URL_RE.fullmatch(url)
    return match is not None and int(match.group(2)) <= 65535


def _check_value(section: str, key: str, value: Any, example: Any) -> str | None:
    where = f"{section}.{key}"
    if isinstance(example, int) and (isinstance(value, bool) or not isinstance(value, int)):
        return f"{where}: precisa ser inteiro"
    if isinstance(example, float) and (
        isinstance(value, bool) or not isinstance(value, (int, float))
    ):
        return f"{where}: precisa ser número"
    if isinstance(example, str) and not isinstance(value, str):
        return f"{where}: precisa ser texto"
    if isinstance(example, list) and (
        not isinstance(value, list) or not all(isinstance(v, str) for v in value)
    ):
        return f"{where}: precisa ser lista de textos"
    if where == "core.log_level" and value not in LOG_LEVELS:
        return f"{where}: use um de {LOG_LEVELS_TEXT}"
    if where == "backup.keep" and not 1 <= value <= 1000:
        return f"{where}: use de 1 a 1000"
    if where == "server.ssh_port" and not 1 <= value <= 65535:
        return f"{where}: porta de 1 a 65535"
    if where == "ai.adapter" and value not in AI_ADAPTERS and not MORE_ADAPTERS_RE.fullmatch(value):
        return f"{where}: use um de {', '.join(AI_ADAPTERS)}, mesh ou conta:NOME"
    if where == "ai.llama_url" and value and not is_local_url(value):
        return f"{where}: só o próprio aparelho, no formato http://127.0.0.1:PORTA"
    if where == "ai.timeout_seconds" and not 1 <= value <= 600:
        return f"{where}: use de 1 a 600"
    if where == "ai.claude_max_usd" and not 0 <= value <= 5:
        return f"{where}: use de 0 (desligado) a 5"
    if where == "worker.profile" and value not in PROFILES:
        return f"{where}: use um de {', '.join(sorted(PROFILES))}"
    return None


def validate(data: dict[str, Any]) -> list[str]:
    errors = []
    for section, body in data.items():
        if section not in BUILTIN_DEFAULTS:
            errors.append(f"seção desconhecida: [{section}]")
            continue
        if not isinstance(body, dict):
            errors.append(f"[{section}] precisa ser uma tabela")
            continue
        for key, value in body.items():
            if key not in BUILTIN_DEFAULTS[section]:
                errors.append(f"chave desconhecida: {section}.{key}")
                continue
            problem = _check_value(section, key, value, BUILTIN_DEFAULTS[section][key])
            if problem:
                errors.append(problem)
    return errors


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except (
        ValueError,
        RecursionError,
    ) as exc:  # TOMLDecodeError e UnicodeDecodeError são ValueError
        raise ConfigError(f"{path}: TOML inválido ({exc})") from exc
    except OSError as exc:
        raise ConfigError(f"{path}: não consegui ler ({exc.strerror})") from exc


def load_config(layers: list[Path]) -> Config:
    """Cada camada (arquivo existente) sobrescreve a anterior, chave por chave."""
    merged = copy.deepcopy(BUILTIN_DEFAULTS)
    for path in layers:
        if not path.is_file():
            continue
        data = _read_toml(path)
        problems = validate(data)
        if problems:
            raise ConfigError(f"{path}: " + "; ".join(problems))
        for section, body in data.items():
            merged[section].update(body)
    return Config(merged)


def load_modules_flags(path: Path | None, names: list[str]) -> dict[str, bool]:
    """Todos ligados por padrão; `modules.toml` só desliga/liga os que conhece."""
    flags = dict.fromkeys(names, True)
    if path is None or not path.is_file():
        return flags
    data = _read_toml(path)
    loose = [name for name in names if name in data]
    if loose:  # `ai = false` fora da tabela deixaria ligado o que a pessoa quis desligar
        raise ConfigError(f"{path}: ponha {', '.join(loose)} dentro de [modules]")
    table = data.get("modules", {})
    if not isinstance(table, dict):
        raise ConfigError(f"{path}: modules precisa ser uma tabela ([modules])")
    for name, value in table.items():
        if name not in flags:
            raise ConfigError(f"{path}: módulo desconhecido '{name}'")
        if not isinstance(value, bool):
            raise ConfigError(f"{path}: modules.{name} precisa ser true ou false")
        flags[name] = value
    return flags
