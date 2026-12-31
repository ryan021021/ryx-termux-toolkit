"""O parser do `ryx`, montado com os módulos ligados. A linha de comando e o painel usam o mesmo."""

from __future__ import annotations

import argparse
from collections.abc import Callable

from ryx import __version__
from ryx.core.registry import Context, Registry, always_on


def _modules(registry: Registry) -> Callable[[argparse.Namespace, Context], int]:
    def run(_args: argparse.Namespace, ctx: Context) -> int:
        for spec, enabled in registry.specs():
            state = "ligado" if enabled else "desligado"
            ctx.out(f"{spec.name} [{spec.stability}, {state}]: {spec.summary}")
        return 0

    return run


def build_parser(registry: Registry) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ryx", description="Toolkit modular para Termux.")
    parser.add_argument("--version", action="version", version=f"ryx {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMANDO")
    sub.add_parser("modules", help="lista os módulos").set_defaults(run=_modules(registry))
    for module in [*always_on(), *registry.enabled_modules()]:
        before = set(sub.choices)
        module.add_parser(sub)
        for command in set(sub.choices) - before:
            sub.choices[command].set_defaults(run=module.run)
    return parser
