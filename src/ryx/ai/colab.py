"""Modelo que a pessoa ligou no Google Colab: endereço, token e a config do OpenCode (ADR-0009).

O token fica na pasta de estado, com permissão 0600: o backup do ryx leva a pasta de configuração,
e o token não pode ir junto. Nenhuma mensagem de erro cita o conteúdo do arquivo.
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ryx.core.config import is_local_url
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.state import save_state
from ryx.network.mesh import save_text_private

VERSION = 1
DEFAULT_CONTEXT = 32768
DEFAULT_REPLY_TOKENS = 4096
MAX_CONTEXT = 1_048_576
MAX_REPLY_TOKENS = 32768
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
REMOTE_URL_RE = re.compile(rf"https://{_LABEL}(?:\.{_LABEL})+(?::([1-9][0-9]{{0,4}}))?")
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}")
TOKEN_RE = re.compile(r"[\x21-\x7e]{0,4096}")


@dataclass(frozen=True)
class Settings:
    url: str
    token: str = field(repr=False)
    model: str
    context: int = DEFAULT_CONTEXT
    max_tokens: int = DEFAULT_REPLY_TOKENS


def normalize_url(raw: str) -> str:
    """`https://nome[:porta]`, com ou sem `/v1`. Sem criptografia, só o próprio aparelho."""
    url = raw.strip().removesuffix("/").removesuffix("/v1").removesuffix("/")
    match = REMOTE_URL_RE.fullmatch(url)
    if is_local_url(url) or (match and int(match.group(1) or 443) <= 65535):
        return url
    raise UserError(
        "endereço do Colab inválido: use https://NOME, como https://exemplo.trycloudflare.com "
        "(http:// mandaria o token sem criptografia)"
    )


def check(settings: Settings) -> Settings:
    if not TOKEN_RE.fullmatch(settings.token):
        raise UserError("token do Colab inválido: sem espaço nem acento")
    if not MODEL_RE.fullmatch(settings.model):
        raise UserError("nome de modelo inválido")
    if not 512 <= settings.context <= MAX_CONTEXT:
        raise UserError(f"--context: use de 512 a {MAX_CONTEXT}")
    if not 1 <= settings.max_tokens <= min(MAX_REPLY_TOKENS, settings.context):
        raise UserError(f"--max-tokens: use de 1 a {MAX_REPLY_TOKENS}, até o tamanho do contexto")
    return settings


def secret_path(paths: Paths) -> Path:
    return paths.state_dir / "colab.json"


def legacy_path(paths: Paths) -> Path:
    """Onde a versão antiga do ryx guardava, na pasta que entra no backup."""
    return paths.config_dir / "colab.json"


def load(paths: Paths) -> Settings | None:
    """O que `colab-set` guardou; sem isso, o arquivo da versão antiga."""
    path = next((p for p in (secret_path(paths), legacy_path(paths)) if p.exists()), None)
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        url, token, model = data["url"], data.get("token", ""), data["model"]
        sizes = (data.get("ctx", DEFAULT_CONTEXT), data.get("max_tokens", DEFAULT_REPLY_TOKENS))
        if not all(isinstance(text, str) for text in (url, token, model)):
            raise ValueError
        if not all(type(size) is int for size in sizes):
            raise ValueError
        return check(Settings(normalize_url(url), token, model, *sizes))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, UserError):
        # Sem encadear nem citar o conteúdo: tem o token.
        raise UserError(f"{path} ilegível ou inválido; rode de novo: ryx ai colab-set") from None


def save(paths: Paths, settings: Settings) -> None:
    check(settings)
    data = {
        "version": VERSION,
        "url": settings.url,
        "token": settings.token,
        "model": settings.model,
        "ctx": settings.context,
        "max_tokens": settings.max_tokens,
    }
    save_state(secret_path(paths), data)
    legacy_path(paths).unlink(missing_ok=True)


def remove(paths: Paths) -> bool:
    found = [path for path in (secret_path(paths), legacy_path(paths)) if path.exists()]
    for path in found:
        path.unlink()
    return bool(found)


# ---------------------------------------------------------------- OpenCode

INSTRUCTIONS = """Você roda no Termux, num celular Android. Responda em português.
- Cumprimento simples: uma frase, sem usar ferramenta.
- Para ver, criar ou editar arquivo e rodar comando, use as ferramentas.
- Seja direto e confira o resultado antes de dizer que terminou.
"""
AGENTS = {
    "fast": ("Respostas curtas", 0.2, "Seja conciso. Use ferramenta só quando precisar."),
    "pro": ("Engenharia de software", 0.35, "Faça a mudança com cuidado e teste o resultado."),
    "architect": ("Pesquisa e planejamento", 0.2, "Confira a evidência antes de recomendar."),
}


def opencode_path(paths: Paths) -> Path:
    return paths.home / ".config" / "opencode" / "opencode.json"


def instructions_path(paths: Paths) -> Path:
    return paths.config_dir / "opencode_instructions.txt"


def read_opencode(paths: Paths) -> dict[str, Any]:
    """A config que já existe. Se não der para ler, recusa: gravar por cima apagaria a da pessoa."""
    path = opencode_path(paths)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise UserError(f"{path} não é JSON puro (pode ter comentário); não mexi nele")
    return data


def uses_colab(config: Mapping[str, Any]) -> bool:
    providers = config.get("provider")
    return isinstance(providers, dict) and "colab" in providers


def _table(config: Mapping[str, Any], key: str) -> dict[str, Any]:
    value = config.get(key, {})
    if not isinstance(value, dict):
        raise UserError(f"opencode.json: '{key}' precisa ser um objeto; não mexi nele")
    return dict(value)


def merge_opencode(
    current: Mapping[str, Any], settings: Settings, instructions: Path
) -> dict[str, Any]:
    """Põe o Colab na config do OpenCode. O resto (plugins, agentes, permissões) fica como está."""
    providers = _table(current, "provider")
    models = _table(_table(providers, "colab"), "models")
    models[settings.model] = {
        "name": f"{settings.model} (Colab)",
        "tool_call": True,
        "reasoning": True,
        "attachment": True,
        "limit": {"context": settings.context, "output": settings.max_tokens},
        "modalities": {"input": ["text", "image"], "output": ["text"]},
    }
    providers["colab"] = {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Colab",
        "options": {"baseURL": f"{settings.url}/v1", "apiKey": settings.token, "timeout": 180000},
        "models": models,
    }
    listed = current.get("instructions", [])
    if not isinstance(listed, list):
        raise UserError("opencode.json: 'instructions' precisa ser uma lista; não mexi nele")
    agents = {
        name: {"description": about, "mode": "primary", "temperature": heat, "prompt": prompt}
        for name, (about, heat, prompt) in AGENTS.items()
    }
    merged = {"$schema": "https://opencode.ai/config.json", **current}
    merged["model"] = merged["small_model"] = f"colab/{settings.model}"
    merged["provider"] = providers
    merged["agent"] = {**agents, **_table(current, "agent")}
    merged["instructions"] = [*listed, *([str(instructions)] * (str(instructions) not in listed))]
    merged.setdefault("permission", {"edit": "ask", "bash": "ask"})
    return merged


def write_opencode(paths: Paths, config: Mapping[str, Any]) -> Path | None:
    """Grava com 0600 (leva o token) e devolve a cópia da config original, feita só uma vez."""
    path = opencode_path(paths).resolve()  # link simbólico continua link
    path.parent.mkdir(parents=True, exist_ok=True)
    original = path.with_name(path.name + ".antes-ryx")
    if path.exists() and not original.exists():
        shutil.copyfile(path, original)
        original.chmod(0o600)
    guide = instructions_path(paths)
    if not guide.exists():
        save_text_private(guide, INSTRUCTIONS)
    # Sem ordenar as chaves: em `permission` do OpenCode, a ordem das regras vale.
    save_text_private(path, json.dumps(config, indent=2, ensure_ascii=False) + "\n")
    return original if original.exists() else None
