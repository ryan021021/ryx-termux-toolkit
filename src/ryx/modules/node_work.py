"""`ryx node`: o que os pares fazem uns pelos outros, da chamada à fila."""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from typing import Any

from ryx import __version__
from ryx.ai import accounts, brains, mesh_help
from ryx.ai.providers import CHAT, HEALTHY
from ryx.core.outcome import UserError
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context
from ryx.core.text import printable
from ryx.network import fleet, mesh_tasks
from ryx.network.errors import MeshError
from ryx.network.rpclog import note
from ryx.work.facts import measure_facts
from ryx.work.kinds import KINDS, MAX_LINE, TaskError, describe_args

MODEL_TTL_S = 60.0


def rpc(args: argparse.Namespace, ctx: Context) -> int:
    """Lado que recebe: o sshd roda isto pelo command= da linha do par. Ignora o comando pedido.

    O par só vê a resposta em JSON. O motivo completo vai para o log deste nó, nunca para o stderr
    da conexão.
    """
    from ryx.host import hosting
    from ryx.network import vouch, wire

    caught: list[Exception] = []
    try:
        if args.key is None:
            raise MeshError(
                "linha antiga no authorized_keys, sem a chave: no nó que recebe, pareie de novo"
            )
        with wire.rpc_slot(ctx.paths, args.peer):
            raw = wire.read_message(sys.stdin.buffer)
            handlers = mesh_tasks.handlers(
                ctx.paths, __version__, ctx.platform.is_termux, ctx.config.get("worker", "profile")
            )
            handlers |= mesh_help.handlers(ctx.paths)
            handlers |= fleet.handlers(ctx.paths, lambda: hosting.runit(ctx))
            handlers |= vouch.handlers(ctx)
            reply = wire.handle_rpc(
                ctx.paths, args.peer, raw, __version__,
                handlers=handlers, key=args.key, on_error=caught.append,
            )  # fmt: skip
    except Exception as exc:
        caught.append(exc)
        reply = wire.refusal(exc)
    if isinstance(sys.stdout, io.TextIOWrapper):
        # O protocolo é UTF-8, seja qual for o idioma do sshd; surrogate solto do par vira "?".
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ctx.out(json.dumps(reply, ensure_ascii=False, sort_keys=True))
    if not reply["ok"]:
        origin = os.environ.get("SSH_CONNECTION", "local").split(" ")[0]
        why = f"{type(caught[0]).__name__}: {caught[0]}" if caught else reply["error"]
        note(ctx.paths, f"recusado: par {args.peer} de {origin}: {why}")
    return 0 if reply["ok"] else 1


def call(args: argparse.Namespace, ctx: Context) -> int:
    reply = mesh_tasks.contact(ctx.paths, args.peer_id, args.type)
    if not reply["ok"]:
        raise UserError(f"o par recusou: {printable(reply.get('error'))}")
    result = reply.get("result")
    if args.json:
        ctx.out(json.dumps(result, sort_keys=True))
    elif isinstance(result, dict):
        for key in sorted(result):
            value = result[key]
            if isinstance(value, dict):
                ctx.out(f"{printable(key)}:")
                for name in sorted(value):
                    text = "não medido" if value[name] is None else value[name]
                    ctx.out(f"  {printable(name)}: {printable(text)}")
                continue
            text = ", ".join(map(str, value)) or "nenhum" if isinstance(value, list) else value
            ctx.out(f"{printable(key)}: {printable(text)}")
    return 0


def _local_brain(ctx: Context, wanted: str | None) -> str:
    if wanted is None:
        local = [x.brain for x in accounts.load(ctx.paths).values() if x.local]
        wanted = (local or ["llama" if ctx.config.get("ai", "llama_url") else ""])[0]
    if not wanted:
        raise UserError("ligue antes um modelo deste aparelho, como: "
                        "ryx accounts connect ollama --apply --yes")  # fmt: skip
    if not brains.stays(ctx.paths, wanted):
        raise UserError("só um modelo que roda neste aparelho pode ajudar outro: a pergunta não "
                        "pode sair dos seus aparelhos")  # fmt: skip
    return wanted


def assist(args: argparse.Namespace, ctx: Context) -> int:
    from ryx.ai import dialogue
    from ryx.host import hosting
    from ryx.network import pairing

    brain = _local_brain(ctx, args.brain)
    peers = pairing.load_peers(ctx.paths)
    ready = [p for p in sorted(peers)
             if peers[p]["state"] == "AUTHORIZED" and "endpoint" in peers[p]]  # fmt: skip
    wanted = args.peer_id or ready
    if not wanted or not set(wanted) <= set(ready):
        raise UserError("diga um aparelho pareado e com endereço; veja: ryx node list")
    if args.serve:
        command = hosting.own_command("node", "assist", *args.peer_id, "--brain", brain, "--yes")
        notes = ["só responde a aparelho seu, com o modelo daqui, e só com folga de bateria"]
        hosting.host(ctx, "ajudante", command, ctx.paths.home, args.apply, args.yes, notes)
        return 0
    seen: dict[str, Any] = {"at": -MODEL_TTL_S, "names": []}

    def models() -> list[str]:
        if time.monotonic() - seen["at"] > MODEL_TTL_S:
            status = dialogue.build(ctx, brain, os.environ).probe()
            good = status.state == HEALTHY
            seen["names"] = [status.model or brains.label(brain)] if good else []
            seen["at"] = time.monotonic() if good else -MODEL_TTL_S
        return list(seen["names"])

    def refuse() -> str | None:
        try:
            dialogue.check_device(ctx, dialogue.build(ctx, brain, os.environ), args.yes)
        except UserError as exc:
            return str(exc)
        return None

    def facts() -> Any:
        profile = ctx.config.get("worker", "profile")
        return measure_facts(ctx.platform.is_termux, profile, ctx.paths.state_dir, 0)

    def think(messages: list[dict[str, str]], max_tokens: int, system: str) -> str:
        provider = dialogue.build(ctx, brain, os.environ)
        size = min(max_tokens, provider.top_tokens)
        if CHAT in provider.supports:
            return provider.chat(messages, size, system).text
        talk = "\n\n".join(item["content"] for item in messages)
        return provider.generate(f"{system}\n\n{talk}", size).text

    names = ", ".join(peers[p]["name"] for p in wanted)
    ctx.out(f"ajudando {names} com {brains.label(brain)}; Ctrl-C encerra")
    sys.stdout.flush()

    def say(text: str) -> None:
        ctx.out(text)
        sys.stdout.flush()

    mesh_help.serve(ctx.paths, wanted, models, facts, refuse, think, ctx.logger, say)
    return 0


def helpers(_args: argparse.Namespace, ctx: Context) -> int:
    found = mesh_help.helpers(ctx.paths)
    if not found:
        ctx.out("ninguém ajudando agora; no outro aparelho, rode: ryx node assist")
    for item in found:
        power = "na tomada" if item.facts.charging or item.facts.mobile is False else "na bateria"
        ctx.out(f"{item.name}: {', '.join(item.models) or 'sem modelo'}, {power}, "
                f"visto há {item.age_s} s")  # fmt: skip
    return 0


def _show_item(ctx: Context, item: dict[str, Any]) -> None:
    what = describe_args(item["args"])
    ctx.out(
        f"{item['key']} {item['state']} {item['kind']} {what} → {item['peer']} "
        f"envios {item['attempts']}"
    )
    if item.get("error"):
        ctx.out(f"  motivo: {printable(item['error'], MAX_LINE)}")
    for name, value in (item.get("result") or {}).items():
        ctx.out(printable(f"  {name}: {value}", MAX_LINE))


def _report(ctx: Context, items: list[dict[str, Any]]) -> int:
    for item in items:
        _show_item(ctx, item)
    waiting = sum(item["state"] == mesh_tasks.PENDING for item in items)
    if waiting:
        ctx.out(f"{waiting} pendente(s): reenvie com ryx node sync --apply")
    bad = any(item["state"] in ("FAILED", mesh_tasks.EXPIRED) for item in items)
    return 1 if bad else 0


def submit(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    try:
        body = KINDS[args.kind].from_path(ctx.paths.config_dir, args.path)
    except TaskError as exc:
        raise UserError(str(exc)) from exc
    if not decision.execute:
        clean = mesh_tasks.check_request(ctx.paths, args.peer_id, args.kind, body)
        ctx.out(
            f"[simulação] pedir {args.kind} de {describe_args(clean)} ao par {args.peer_id} "
            f"({decision.reason})"
        )
        return 0
    key = mesh_tasks.enqueue(ctx.paths, args.peer_id, args.kind, body)
    item, _answered = mesh_tasks.deliver(ctx.paths, key)
    return _report(ctx, [item])


def sync(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    if not decision.execute:
        items = mesh_tasks.load_outbox(ctx.paths)
        waiting = sum(item["state"] == mesh_tasks.PENDING for item in items)
        ctx.out(f"[simulação] reenviar {waiting} pedido(s) pendente(s) ({decision.reason})")
        return 0
    items = mesh_tasks.sync(ctx.paths)
    if not items:
        ctx.out("nada pendente")
    return _report(ctx, items)


def outbox(_args: argparse.Namespace, ctx: Context) -> int:
    items = mesh_tasks.load_outbox(ctx.paths)
    if not items:
        ctx.out("fila de saída vazia")
    for item in items:
        _show_item(ctx, item)
    return 0
