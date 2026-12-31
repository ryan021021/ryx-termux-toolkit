"""Um arquivo por jeito de falar com uma IA, todos com o contrato de `ryx.ai.providers.Provider`.

Provedor novo: um arquivo aqui e uma linha em `build`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from ryx.ai import grok as xai
from ryx.ai.adapters.claude import ClaudeCode
from ryx.ai.adapters.colab import Colab
from ryx.ai.adapters.grok import Grok
from ryx.ai.adapters.llama import LlamaServer
from ryx.ai.adapters.rules import Rules
from ryx.ai.colab import Settings
from ryx.ai.providers import KEY_VAR, Provider, ProviderError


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
