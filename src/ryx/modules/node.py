"""Mesh v1 (ADR-0004): identidade, pareamento, RPC tipado e tarefa remota pelo OpenSSH.

Escritas são simulação sem --apply; parear mexe no ~/.ssh/authorized_keys e exige --yes, assim
como liberar um tipo de tarefa para um par.
"""

from __future__ import annotations

import argparse
import json

from ryx.ai import brains
from ryx.core.outcome import UserError, add_apply_flags, report
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context, ModuleSpec
from ryx.core.text import printable
from ryx.modules import node_pair, node_work
from ryx.network import fleet, mesh_diag, mesh_tasks, pairing, panel_app, wire
from ryx.network.errors import LinkError, MeshError

SPEC = ModuleSpec("node", "mesh pelo OpenSSH: identidade, pareamento, RPC tipado e tarefa remota")

FLEET_FACTS = (
    ("battery_percent", "bateria", "%"),
    ("temperature_c", "temperatura", " °C"),
    ("mem_available_mb", "memória livre", " MB"),
    ("disk_free_mb", "espaço livre", " MB"),
)


def _fleet(args: argparse.Namespace, ctx: Context) -> int:
    found = fleet.look(ctx.paths)
    if args.json:
        ctx.out(json.dumps(found, ensure_ascii=False, sort_keys=True))
        return 0
    if not found:
        ctx.out("nenhum outro aparelho com endereço; comece com: ryx node card")
    for item in found:
        ctx.out(f"{item['name']}: {'no ar' if item['online'] else 'fora do ar'}")
        facts = item["facts"]
        for key, title, unit in FLEET_FACTS:
            if facts.get(key) is not None:
                ctx.out(f"  {title}: {facts[key]}{unit}")
        for service in item["services"] or []:
            ctx.out(f"  serviço {service['name']}: {service['state']}")
        if item["detail"]:
            ctx.out(f"  {item['detail']}")
    return 0 if all(item["online"] for item in found) else 1


def _service(args: argparse.Namespace, ctx: Context) -> int:
    peer = pairing.load_peers(ctx.paths).get(args.peer_id)
    if peer is None or peer["state"] != "AUTHORIZED":
        raise UserError(f"par não autorizado: {args.peer_id}")
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    what = f"{args.order} {printable(args.name, 60)} em {peer['name']}"
    if not decision.execute:
        ctx.out(f"[simulação] {what} ({decision.reason})")
        return 0
    state = fleet.order(ctx.paths, args.peer_id, args.name, args.order)
    ctx.logger.info("frota: %s", what)
    ctx.out(f"{args.name} em {peer['name']}: {state}")
    return 0


def _presence(ctx: Context, peer_id: str) -> str:
    state, age = mesh_tasks.presence(ctx.paths, peer_id)
    return f"{state} (última resposta: {'nunca' if age is None else f'há {age} s'})"


def _list(_args: argparse.Namespace, ctx: Context) -> int:
    peers = pairing.load_peers(ctx.paths)
    if not peers:
        ctx.out("nenhum par")
        return 0
    for peer_id in sorted(peers):
        peer = peers[peer_id]
        endpoint = peer.get("endpoint")
        where = f" {endpoint['user']}@{endpoint['host']}:{endpoint['port']}" if endpoint else ""
        line = f"{peer_id} {peer['state']} {peer['name']} {peer['fingerprint']}{where}"
        kinds = mesh_tasks.granted(peer_id, peer)
        if kinds:
            line += f" roda aqui: {', '.join(kinds)}"
        if peer.get("calls_only"):
            line += " só este aparelho chama"
        if mesh_tasks.may_help(peer_id, peer):
            line += " pode responder por este nó"
        if mesh_tasks.may_control(peer_id, peer):
            line += " pode comandar serviços daqui"
        if mesh_tasks.PANEL in mesh_tasks.powers(peer_id, peer):
            line += " pode abrir o painel daqui"
        if mesh_tasks.INTRODUCE in mesh_tasks.powers(peer_id, peer):
            line += " pode trazer aparelhos"
        if peer.get("via"):
            line += f" trazido por {peer['via']}"
        ctx.out(line)
        if endpoint:
            ctx.out(f"  {_presence(ctx, peer_id)}")
    return 0


def _grant(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    peer = pairing.load_peers(ctx.paths).get(args.peer_id)
    if peer is None or peer["state"] != "AUTHORIZED":
        raise UserError(f"par não autorizado: {args.peer_id}")
    if args.kind == mesh_tasks.HELP:
        if not decision.execute:
            ctx.out(
                f"[simulação] deixar {peer['name']} ({args.peer_id}) responder perguntas deste nó, "
                f"com o modelo que roda lá ({decision.reason})"
            )
            ctx.out("  ele lê o texto das perguntas que os seus agentes e bots mandarem ao mesh")
            return 0
        mesh_tasks.grant(ctx.paths, args.peer_id, args.kind)
        ctx.out(f"{peer['name']} ({args.peer_id}) pode responder por este nó")
        ctx.out("nele, rode: ryx node assist")
        return 0
    if args.kind == mesh_tasks.PANEL:
        port = panel_app.key(ctx.paths)[0]
        if not decision.execute:
            ctx.out(f"[simulação] deixar {peer['name']} ({args.peer_id}) abrir o painel daqui e "
                    f"mandar neste servidor inteiro ({decision.reason})")  # fmt: skip
            ctx.out(f"  pelo SSH, com a chave dele, e só até 127.0.0.1:{port}")
            ctx.out("  é como entregar este celular desbloqueado: libere só para aparelho seu")
            ctx.out("  permissão e quem entra na rede continuam só na tela deste celular")
            return 0
        mesh_tasks.grant(ctx.paths, args.peer_id, args.kind)
        pairing.reach_panel(ctx.paths, ctx.paths.home, args.peer_id, port)
        ctx.out(f"{peer['name']} ({args.peer_id}) pode abrir o painel daqui")
        return 0
    if args.kind == mesh_tasks.INTRODUCE:
        if not decision.execute:
            ctx.out(f"[simulação] deixar {peer['name']} ({args.peer_id}) trazer outros aparelhos, "
                    f"já podendo abrir o painel daqui ({decision.reason})")  # fmt: skip
            ctx.out("  o computador que entrar nele chega aqui também, sem perguntar nesta tela")
            ctx.out("  tirar este par da rede tira junto quem ele trouxe")
            return 0
        mesh_tasks.grant(ctx.paths, args.peer_id, args.kind)
        ctx.out(f"{peer['name']} ({args.peer_id}) pode trazer aparelhos para cá")
        return 0
    if args.kind == mesh_tasks.SERVICES:
        if not decision.execute:
            ctx.out(f"[simulação] deixar {peer['name']} ({args.peer_id}) ver os serviços daqui e "
                    f"ligar, parar ou religar os criados pelo ryx ({decision.reason})")  # fmt: skip
            return 0
        mesh_tasks.grant(ctx.paths, args.peer_id, args.kind)
        ctx.out(f"{peer['name']} ({args.peer_id}) pode comandar os serviços do ryx neste nó")
        return 0
    if not decision.execute:
        ctx.out(
            f"[simulação] deixar {peer['name']} ({args.peer_id}) rodar {args.kind} neste nó, "
            f"em arquivos de {ctx.paths.config_dir} ({decision.reason})"
        )
        return 0
    mesh_tasks.grant(ctx.paths, args.peer_id, args.kind)
    ctx.out(f"{peer['name']} ({args.peer_id}) pode rodar {args.kind} neste nó")
    return 0


def _deny(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] tirar {args.kind} de {args.peer_id} ({decision.reason})")
        return 0
    if args.kind == mesh_tasks.PANEL:
        try:
            mesh_tasks.deny(ctx.paths, args.peer_id, args.kind)  # vale já, até com túnel aberto
        finally:
            pairing.reach_panel(ctx.paths, ctx.paths.home, args.peer_id, None)
        ctx.out(f"{args.peer_id} não abre mais o painel daqui")
        return 0
    mesh_tasks.deny(ctx.paths, args.peer_id, args.kind)
    ctx.out(f"{args.peer_id} não pode mais rodar {args.kind} neste nó")
    return 0


def _check(args: argparse.Namespace, ctx: Context) -> int:
    """Heartbeat sob demanda: um ping por par com endereço. Não há processo em segundo plano."""
    peers = pairing.load_peers(ctx.paths)
    if args.peer_id is not None and args.peer_id not in peers:
        raise UserError(f"par desconhecido: {args.peer_id}")
    wanted = (
        [args.peer_id] if args.peer_id else [p for p in sorted(peers) if "endpoint" in peers[p]]
    )
    if not wanted:
        ctx.out("nenhum par com endereço")
        return 0
    failed = 0
    for peer_id in wanted:
        detail = ""
        try:
            reply = mesh_tasks.contact(ctx.paths, peer_id, "ping")
            if not reply["ok"]:
                detail = f": recusou: {printable(reply.get('error'))}"
        except LinkError as exc:
            detail = f": {exc}"
        failed += bool(detail)
        ctx.out(f"{peer_id} {peers[peer_id]['name']} {_presence(ctx, peer_id)}{detail}")
    return 1 if failed else 0


def _diag(args: argparse.Namespace, ctx: Context) -> int:
    return report(ctx, mesh_diag.diagnose(ctx.paths, args.peer_id))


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
    pair.add_argument(
        "--call-only",
        action="store_true",
        help="só este aparelho chama o outro, que não ganha entrada aqui (sempre no Windows)",
    )
    pair.add_argument(
        "--accept-revoked-key",
        action="store_true",
        help="confirma que a chave de um par revogado pode voltar",
    )
    host_keys = pair.add_mutually_exclusive_group()
    host_keys.add_argument("--host-key", help="chave de host do sshd do par")
    host_keys.add_argument("--host-key-file", help="arquivo com a chave de host do sshd do par")
    add_apply_flags(pair)
    card = actions.add_parser("card", help="cartão de uma linha, para parear outro aparelho")
    card.add_argument("--name", help="como este aparelho aparece no outro (padrão: marca e modelo)")
    card.add_argument("--host", help="endereço deste aparelho, se não for o do Wi-Fi")
    shown = actions.add_parser("invite", help="mostra um código para outro aparelho entrar")
    shown.add_argument("--host", help="endereço deste aparelho, se não for o do Wi-Fi")
    add_apply_flags(shown)
    enter = actions.add_parser("enter", help="entra na rede com o código da tela do outro")
    enter.add_argument("code", help="as 24 letras e números")
    add_apply_flags(enter)
    join = actions.add_parser("join", help="pareia com o cartão de outro aparelho")
    join.add_argument("card", help="a linha que começa com ryx1.")
    join.add_argument("--check", required=True, help="a conferência lida na tela do outro")
    join.add_argument("--name", help="outro apelido para ele aqui")
    join.add_argument("--call-only", action="store_true", help="ele não ganha entrada aqui")
    join.add_argument("--accept-revoked-key", action="store_true", help="aceita par já revogado")
    add_apply_flags(join)
    view = actions.add_parser("fleet", help="todos os aparelhos de uma vez: medidas e serviços")
    view.add_argument("--json", action="store_true")
    service = actions.add_parser("service", help="liga, para ou religa um serviço de outro")
    service.add_argument("peer_id")
    service.add_argument("order", choices=fleet.ACTIONS)
    service.add_argument("name")
    add_apply_flags(service)
    revoke = actions.add_parser("revoke", help="revoga um par e tira a chave dele")
    revoke.add_argument("peer_id")
    add_apply_flags(revoke)
    actions.add_parser("list", help="lista os pares e o estado de cada um")
    rpc = actions.add_parser("rpc", help="uso interno: comando forçado do sshd para um par")
    rpc.add_argument("--peer", required=True)
    rpc.add_argument("--key", help="impressão digital da chave que abriu a conexão")
    call = actions.add_parser("call", help="manda uma mensagem tipada a um par")
    call.add_argument("peer_id")
    call.add_argument("type", choices=wire.READ_TYPES)
    call.add_argument("--json", action="store_true", help="resultado em JSON")
    grant = actions.add_parser("grant", help="deixa um par rodar um tipo de tarefa neste nó")
    deny = actions.add_parser("deny", help="tira a liberação dada com grant")
    for sub in (grant, deny):
        sub.add_argument("peer_id")
        sub.add_argument("kind", choices=mesh_tasks.grantable())
        add_apply_flags(sub)
    assist = actions.add_parser(
        "assist", help="responde às perguntas de outro aparelho seu com o modelo daqui"
    )
    assist.add_argument("peer_id", nargs="*", help="quem ajudar (padrão: todos com endereço)")
    assist.add_argument("--brain", type=brains.argument, help="modelo deste aparelho que responde")
    assist.add_argument("--serve", action="store_true", help="fica no ar como serviço (Termux)")
    add_apply_flags(assist)
    actions.add_parser("helpers", help="quem está ajudando este nó agora, do melhor para o pior")
    check = actions.add_parser("check", help="ping em um par, ou em todos os que têm endereço")
    check.add_argument("peer_id", nargs="?")
    diag = actions.add_parser("diag", help="explica por que este nó não fala com um par")
    diag.add_argument("peer_id")
    submit = actions.add_parser("submit", help="pede uma tarefa a um par e guarda o resultado")
    submit.add_argument("peer_id")
    submit.add_argument("kind", choices=mesh_tasks.remote_kinds())
    submit.add_argument(
        "path", help="checksum: arquivo da pasta de config do par; outros: da deste nó"
    )
    add_apply_flags(submit)
    sync = actions.add_parser("sync", help="reenvia os pedidos pendentes da fila de saída")
    add_apply_flags(sync)
    actions.add_parser("outbox", help="lista os pedidos enviados, pendentes e resultados")


_HANDLERS = {
    "init": node_pair.init,
    "identity": node_pair.identity,
    "pair": node_pair.pair,
    "card": node_pair.card,
    "join": node_pair.join,
    "invite": node_pair.invite,
    "enter": node_pair.enter,
    "fleet": _fleet,
    "service": _service,
    "revoke": node_pair.revoke,
    "list": _list,
    "rpc": node_work.rpc,
    "call": node_work.call,
    "grant": _grant,
    "deny": _deny,
    "assist": node_work.assist,
    "helpers": node_work.helpers,
    "check": _check,
    "diag": _diag,
    "submit": node_work.submit,
    "sync": node_work.sync,
    "outbox": node_work.outbox,
}


def run(args: argparse.Namespace, ctx: Context) -> int:
    handler = _HANDLERS.get(args.action)
    if handler is None:
        raise UserError(f"ação desconhecida: {args.action}")
    try:
        return handler(args, ctx)
    except MeshError as exc:
        raise UserError(str(exc)) from exc
