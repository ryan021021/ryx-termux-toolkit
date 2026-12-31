"""A config e os módulos ligados, lidos do mesmo jeito por todo comando e pelo painel."""

from __future__ import annotations

from collections.abc import Mapping

from ryx.core.config import Config, ConfigError, load_config, load_modules_flags
from ryx.core.paths import Paths, find_resource
from ryx.core.registry import MODULE_NAMES


def load_settings(
    paths: Paths, env: Mapping[str, str]
) -> tuple[Config, dict[str, bool], str | None]:
    """Config e módulos; config inválida não impede o `doctor` de explicar o problema."""
    default = find_resource("config/default.toml", paths, env)
    modules = paths.config_dir / "modules.toml"
    if not modules.is_file():
        modules = find_resource("config/modules.toml", paths, env) or modules
    layers = [p for p in (default, paths.user_config) if p is not None]
    try:
        config, error = load_config(layers), None
    except ConfigError as exc:
        config, error = load_config([]), str(exc)
    return config, load_modules_flags(modules, MODULE_NAMES), error
