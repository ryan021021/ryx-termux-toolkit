"""Mesh v1 (ADR-0004): identidade do nó, pareamento, revogação e RPC tipado pelo OpenSSH.

Escritas são simulação sem --apply; parear mexe no ~/.ssh/authorized_keys e exige --yes.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from ryx import __version__, mesh
from ryx.mesh import MeshError
from ryx.modules import UserError, add_apply_flags
from ryx.permissions import Risk, decide
from ryx.registry import Context, ModuleSpec

SPEC = ModuleSpec("node", "mesh pelo OpenSSH: identidade, pareamento, revogação e RPC tipado")

# Onde o sshd costuma guardar a chave de host ed25519 (Linux e Termux).
HOST_KEY_CANDIDATES = ("/etc/ssh/ssh_host_ed25519_key.pub", "etc/ssh/ssh_host_ed25519_key.pub")


def _host_key_files(ctx: Context) -> list[Path]:
    found = [Path(HOST_KEY_CANDIDATES[0])]
    prefix = ctx.platform.prefix if ctx.platform.is_termux else None
    if prefix:
        found.insert(0, Path(prefix) / HOST_KEY_CANDIDATES[1])
    return found


def _read_line(path: str, what: str) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise UserError(f"não consegui ler {what} em {path}: {exc}") from exc
    return text.strip()


def _init(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    current = mesh.load_identity(ctx.paths)
    if current is not None:
        ctx.out(f"identidade já existe: {current.node_id} ({current.key.fingerprint})")
        return 0
    if not decision.execute:
        where = mesh.mesh_files(ctx.paths).root
        ctx.out(f"[simulação] gerar chave ed25519 do nó em {where} ({decision.reason})")
        return 0
    identity = mesh.create_identity(ctx.paths)
    ctx.out(f"nó {identity.node_id} criado")
    ctx.out(f"impressão digital: {identity.key.fingerprint}")
    ctx.out("mostre esta impressão digital no outro aparelho com: ryx node identity")
    return 0


def _identity(_args: argparse.Namespace, ctx: Context) -> int:
    identity = mesh.load_identity(ctx.paths)
    if identity is None:
        raise UserError("este nó ainda não tem identidade: rode ryx node init --apply")
    ctx.out(f"node_id: {identity.node_id}")
    ctx.out(f"chave: {identity.key.line}")
    ctx.out(f"impressão digital: {identity.key.fingerprint}")
    for path in _host_key_files(ctx):
        try:
            host_key = mesh.parse_public_key(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, MeshError):
            continue
        ctx.out(f"chave do sshd: {host_key.line} (de {path})")
        ctx.out(f"impressão digital do sshd: {host_key.fingerprint}")
        break
    else:
        ctx.out("chave do sshd: não encontrada (sem sshd, este nó só chama; não recebe)")
    return 0


def _endpoint(args: argparse.Namespace) -> mesh.Endpoint | None:
    host_key = args.host_key
    if args.host_key_file:
        host_key = _read_line(args.host_key_file, "a chave do sshd")
    given = [args.host, args.user, host_key]
    if not any(given):
        return None
    if not all(given):
        raise UserError("para chamar o par, informe juntos --host, --user e --host-key")
    return mesh.make_endpoint(args.host, args.port, args.user, host_key)


def _pair(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    key_text = args.pubkey if args.pubkey else _read_line(args.pubkey_file, "a chave do par")
    plan = mesh.plan_pair(
        ctx.paths, args.peer_id, args.name, key_text, args.fingerprint, _endpoint(args)
    )
    command = mesh.forced_command()
    target = mesh.authorized_keys_path(ctx.paths.home)
    verb = "reautorizar" if plan.replaces else "autorizar"
    if not decision.execute:
        ctx.out(f"[simulação] {verb} {plan.name} ({plan.peer_id}, {plan.key.fingerprint})")
        ctx.out(f"[simulação] linha em {target}:")
        ctx.out("  " + mesh.authorized_line(plan.peer_id, plan.key, command))
        ctx.out(f"[simulação] nada gravado ({decision.reason})")
        return 0
    backup = mesh.apply_pair(ctx.paths, ctx.paths.home, plan, command)
    ctx.out(f"par {plan.name} ({plan.peer_id}) autorizado; só pode rodar: ryx node rpc")
    if backup is not None:
        ctx.out(f"cópia do authorized_keys anterior: {backup}")
    return 0


def _revoke(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    peers = mesh.load_peers(ctx.paths)
    if args.peer_id not in peers:
        raise UserError(f"par desconhecido: {args.peer_id}")
    if not decision.execute:
        ctx.out(f"[simulação] revogar {args.peer_id} e tirar a linha dele ({decision.reason})")
        return 0
    backup = mesh.revoke(ctx.paths, ctx.paths.home, args.peer_id, mesh.forced_command())
    ctx.out(f"par {args.peer_id} revogado; a chave dele saiu do authorized_keys")
    if backup is not None:
        ctx.out(f"cópia do authorized_keys anterior: {backup}")
    return 0


def _list(_args: argparse.Namespace, ctx: Context) -> int:
    peers = mesh.load_peers(ctx.paths)
    if not peers:
        ctx.out("nenhum par")
        return 0
    for peer_id in sorted(peers):
        peer = peers[peer_id]
        endpoint = peer.get("endpoint")
        where = f" {endpoint['user']}@{endpoint['host']}:{endpoint['port']}" if endpoint else ""
        ctx.out(f"{peer_id} {peer['state']} {peer['name']} {peer['fingerprint']}{where}")
    return 0


def _rpc(args: argparse.Namespace, ctx: Context) -> int:
    """Lado que recebe: o sshd roda isto pelo command= da linha do par. Ignora o comando pedido."""
    raw = sys.stdin.buffer.read(mesh.MAX_MESSAGE_BYTES + 1)
    reply = mesh.handle_rpc(ctx.paths, args.peer, raw, __version__)
    ctx.out(json.dumps(reply, ensure_ascii=False, sort_keys=True))
    if not reply["ok"]:
        origin = os.environ.get("SSH_CONNECTION", "local").split(" ")[0]
        ctx.logger.warning("mesh rpc recusado: par %s de %s: %s", args.peer, origin, reply["error"])
    return 0 if reply["ok"] else 1


def _call(args: argparse.Namespace, ctx: Context) -> int:
    reply = mesh.call(ctx.paths, args.peer_id, args.type)
    if not reply["ok"]:
        raise UserError(f"o par recusou: {reply.get('error')}")
    result = reply.get("result")
    if args.json:
        ctx.out(json.dumps(result, ensure_ascii=False, sort_keys=True))
    elif isinstance(result, dict):
        for key in sorted(result):
            ctx.out(f"{key}: {result[key]}")
    return 0


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("node", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    init = actions.add_parser("init", help="gera a identidade ed25519 deste nó")
    add_apply_flags(init)
    actions.add_parser("identity", help="mostra id, chave e impressão digital deste nó")
    pair = actions.add_parser("pair", help="autoriza um par depois de conferir a impressão digital")
    pair.add_argument("peer_id", help="node_id do par (de ryx node identity no outro aparelho)")
    pair.add_argument("name", help="apelido do par (minúsculas, números e '-')")
    keys = pair.add_mutually_exclusive_group(required=True)
    keys.add_argument("--pubkey", help="linha da chave do par (ssh-ed25519 AAAA…)")
    keys.add_argument("--pubkey-file", help="arquivo com a chave do par")
    pair.add_argument(
        "--fingerprint", required=True, help="impressão digital lida na tela do outro aparelho"
    )
    pair.add_argument("--host", help="endereço do par, para ryx node call")
    pair.add_argument("--port", type=int, default=22, help="porta do sshd do par (padrão 22)")
    pair.add_argument("--user", help="usuário do sshd do par")
    host_keys = pair.add_mutually_exclusive_group()
    host_keys.add_argument("--host-key", help="chave de host do sshd do par")
    host_keys.add_argument("--host-key-file", help="arquivo com a chave de host do sshd do par")
    add_apply_flags(pair)
    revoke = actions.add_parser("revoke", help="revoga um par e tira a chave dele")
    revoke.add_argument("peer_id")
    add_apply_flags(revoke)
    actions.add_parser("list", help="lista os pares e o estado de cada um")
    rpc = actions.add_parser("rpc", help="uso interno: comando forçado do sshd para um par")
    rpc.add_argument("--peer", required=True)
    call = actions.add_parser("call", help="manda uma mensagem tipada a um par")
    call.add_argument("peer_id")
    call.add_argument("type", choices=mesh.MESSAGE_TYPES)
    call.add_argument("--json", action="store_true", help="resultado em JSON")


_HANDLERS = {
    "init": _init,
    "identity": _identity,
    "pair": _pair,
    "revoke": _revoke,
    "list": _list,
    "rpc": _rpc,
    "call": _call,
}


def run(args: argparse.Namespace, ctx: Context) -> int:
    handler = _HANDLERS.get(args.action)
    if handler is None:
        raise UserError(f"ação desconhecida: {args.action}")
    try:
        return handler(args, ctx)
    except MeshError as exc:
        raise UserError(str(exc)) from exc
