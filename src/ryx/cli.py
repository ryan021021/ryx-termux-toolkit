"""Linha de comando do ryx: monta os subcomandos dos módulos ligados e despacha."""

from __future__ import annotations

import os
import sys
import tarfile
from collections.abc import Callable, Mapping, Sequence

from ryx.core.commands import build_parser
from ryx.core.config import ConfigError
from ryx.core.interrupt import Interrupted, graceful
from ryx.core.logger import get_logger
from ryx.core.outcome import UserError
from ryx.core.paths import resolve_paths
from ryx.core.platform import detect
from ryx.core.registry import Context, build_registry
from ryx.core.settings import load_settings
from ryx.core.state import StateError
from ryx.host.backup import (
    BackupError,
)

EXIT_FAIL = 1


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    out: Callable[[str], None] = print,
) -> int:
    try:
        with graceful():
            return _main(argv, os.environ if env is None else env, out)
    except Interrupted as exc:
        print("interrompido", file=sys.stderr)
        return 128 + exc.signum
    except KeyboardInterrupt:
        return 130


def _main(argv: Sequence[str] | None, env: Mapping[str, str], out: Callable[[str], None]) -> int:
    paths = resolve_paths(env)
    try:
        config, flags, config_error = load_settings(paths, env)
        registry = build_registry(flags)
        args = build_parser(registry).parse_args(argv)
        if config_error and args.command not in ("doctor", "info", "modules"):
            raise ConfigError(config_error)
        log_file = paths.log_file if env.get("RYX_LOG_FILE") == "1" else None
        logger = get_logger(config.get("core", "log_level"), log_file)
        ctx = Context(paths, config, logger, detect(env), out, config_error)
        return args.run(args, ctx)
    except (UserError, ConfigError, StateError, BackupError, OSError, tarfile.TarError) as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return EXIT_FAIL
    except SystemExit as exc:  # argparse: --help, --version e erro de uso
        return exc.code if isinstance(exc.code, int) else 2


if __name__ == "__main__":
    sys.exit(main())
