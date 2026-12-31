"""doctor e info: olham o ambiente e dizem o que fazer. Nunca alteram nada."""

from __future__ import annotations

import argparse
import json
import textwrap

from ryx import __version__
from ryx.core import capabilities
from ryx.core.outcome import FAIL, report, worst
from ryx.core.registry import Context, ModuleSpec
from ryx.ops import doctor

SPEC = ModuleSpec("diagnostics", "doctor e info: verifica o ambiente sem alterar nada")


def format_narrow(text: str, width: int = 40) -> list[str]:
    """Quebra linhas preservando indentação e garantindo limite de largura de tela."""
    lines: list[str] = []
    for paragraph in text.splitlines():
        if not paragraph:
            lines.append("")
            continue
        if len(paragraph) <= width:
            lines.append(paragraph)
        else:
            sublines = textwrap.wrap(
                paragraph, width=width, break_long_words=True, break_on_hyphens=True
            )
            lines.extend(sublines if sublines else [""])
    return lines


def _doctor(ctx: Context, args: argparse.Namespace) -> int:
    checks = doctor.run_checks(ctx)
    result = worst(checks)
    found = capabilities.collect(ctx.platform.is_termux)
    now = capabilities.utcnow()
    node_state, severity = doctor.determine_node_state(checks, found, now=now)

    if args.json:
        payload = {
            "status": result,
            "node_state": node_state,
            "severity": severity,
            "checks": [c.__dict__ for c in checks],
            "capabilities": [cap.as_dict(now) for cap in found],
        }
        ctx.out(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        code = report(ctx, checks)
        state_msg = f"nó: {node_state} (severidade: {severity})"
        for line in format_narrow(state_msg, width=40):
            ctx.out(line)
        ctx.out(f"resultado: {result}")
        return code
    return 1 if result == FAIL else 0


def _info(ctx: Context, _args: argparse.Namespace) -> int:
    ctx.out(f"ryx {__version__}")
    for key, value in ctx.platform.as_dict().items():
        ctx.out(f"{key}: {value}")
    for name in ("config_dir", "data_dir", "state_dir", "backup_dir"):
        ctx.out(f"{name}: {getattr(ctx.paths, name)}")
    return 0


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    doctor = subparsers.add_parser("doctor", help="diagnóstico do ambiente")
    doctor.add_argument("--json", action="store_true", help="saída em JSON")
    doctor.set_defaults(handler=_doctor)
    info = subparsers.add_parser("info", help="plataforma e pastas")
    info.set_defaults(handler=_info)


def run(args: argparse.Namespace, ctx: Context) -> int:
    return args.handler(ctx, args)
