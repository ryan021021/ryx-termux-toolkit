"""Mesh v1 (ADR-0004): identidade, pareamento, RPC tipado e tarefa remota pelo OpenSSH.

Escritas são simulação sem --apply; parear mexe no ~/.ssh/authorized_keys e exige --yes, assim
como liberar um tipo de tarefa para um par.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from ryx import __version__
from ryx.ai import accounts, brains
from ryx.ai.providers import CHAT, HEALTHY
from ryx.core.facts import measure_facts
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context, ModuleSpec
from ryx.core.text import printable
from ryx.dashboard import panel_app
from ryx.host import phones
from ryx.modules import UserError, add_apply_flags, report
from ryx.network import fleet, mesh, mesh_diag, mesh_help, mesh_tasks
from ryx.network.mesh import MeshError
from ryx.network.rpclog import note
from ryx.work.taskqueue import KINDS, MAX_LINE, TaskError, describe_args

SPEC = ModuleSpec("node", "mesh pelo OpenSSH: identidade, pareamento, RPC tipado e tarefa remota")

MODEL_TTL_S = 60.0
FLEET_FACTS = (
    ("battery_percent", "bateria", "%"),
    ("temperature_c", "temperatura", " °C"),
    ("mem_available_mb", "memória livre", " MB"),
    ("disk_free_mb", "espaço livre", " MB"),
)

# Onde o sshd costuma guardar a chave de host ed25519 (Linux e Termux).
HOST_KEY_CANDIDATES = ("/etc/ssh/ssh_host_ed25519_key.pub", "etc/ssh/ssh_host_ed25519_key.pub")


def _host_key_files(ctx: Context) -> list[Path]:
    found = [Path(HOST_KEY_CANDIDATES[0])]
    prefix = ctx.platform.prefix if ctx.platform.is_termux else None
    if prefix:
        found.insert(0, Path(prefix) / HOST_KEY_CANDIDATES[1])
    return found


def host_key(ctx: Context) -> mesh.PublicKey | None:
    for path in _host_key_files(ctx):
        try:
            return mesh.parse_public_key(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, MeshError):
            continue
    return None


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
    sshd_key = host_key(ctx)
    if sshd_key is not None:
        ctx.out(f"chave do sshd: {sshd_key.line}")
        ctx.out(f"impressão digital do sshd: {sshd_key.fingerprint}")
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
    # No Windows o ryx não mexe no sshd: o computador chama os outros, e ninguém entra nele.
    calls_only = args.call_only or os.name == "nt"
    if calls_only and plan.endpoint is None:
        raise UserError("este aparelho só chama: informe --host, --user e a chave do sshd de lá")
    command = None if calls_only else mesh.forced_command()
    target = mesh.authorized_keys_path(ctx.paths.home)
    verb = "reautorizar" if plan.replaces else "autorizar"
    if plan.revoked_key:
        ctx.out(
            f"ATENÇÃO: esta chave é do par revogado {plan.revoked_key}. Para devolver o acesso, "
            "além de --apply --yes, acrescente --accept-revoked-key"
        )
    if not decision.execute:
        ctx.out(f"[simulação] {verb} {plan.name} ({plan.peer_id}, {plan.key.fingerprint})")
        if command is None:
            ctx.out("[simulação] só este aparelho chama o outro; ninguém ganha entrada aqui")
        else:
            ctx.out(f"[simulação] linha em {target}:")
            ctx.out("  " + mesh.authorized_line(plan.peer_id, plan.key, command))
        ctx.out(f"[simulação] nada gravado ({decision.reason})")
        return 0
    backup = mesh.apply_pair(
        ctx.paths, ctx.paths.home, plan, command,
        accept_revoked=args.accept_revoked_key, calls_only=calls_only,
    )  # fmt: skip
    if calls_only:
        ctx.out(f"par {plan.name} ({plan.peer_id}) gravado; este aparelho chama, e ele não entra")
    else:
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
    tell = mesh.farewell(ctx.paths, args.peer_id)
    done = mesh_tasks.revoke(ctx.paths, ctx.paths.home, args.peer_id)
    ctx.out(f"par {args.peer_id} revogado; a linha dele saiu do bloco do ryx no authorized_keys")
    if done.cancelled:
        ctx.out(f"{done.cancelled} tarefa(s) dele cancelada(s) na fila")
    if done.problem:
        ctx.out(f"aviso: {done.problem}")
    if done.backup is not None:
        ctx.out(f"cópia do authorized_keys anterior: {done.backup}")
    if done.loose:
        ctx.out(
            "ATENÇÃO: a chave dele CONTINUA valendo fora do bloco do ryx: "
            f"{'; '.join(done.loose)}. Lá ela dá shell livre. "
            "O ryx não apaga linha que não escreveu: tire à mão."
        )
    if tell():
        ctx.out("ele foi avisado e também tirou este aparelho")
    else:
        ctx.out("ele não respondeu ao aviso: lá, tire este aparelho também")
    return 0


def _card(args: argparse.Namespace, ctx: Context) -> int:
    from ryx.modules import server

    identity = mesh.load_identity(ctx.paths)
    if identity is None:
        raise UserError("este nó ainda não tem identidade: rode ryx node init --apply")
    sshd_key = host_key(ctx)
    address, mobile_only = server.network()
    user = server.login_name()
    if sshd_key is None or user is None:
        raise UserError("sem sshd este aparelho não recebe; rode antes: ryx server setup")
    if args.host is None and (address is None or mobile_only):
        raise UserError("fora do Wi-Fi não há endereço para os outros; entre na mesma rede, ou "
                        "diga o da sua VPN com --host")  # fmt: skip
    name = args.name or phones.slug(phones.look(ctx.platform))
    port = ctx.config.get("server", "ssh_port")
    where = mesh.make_endpoint(args.host or str(address), port, user, sshd_key.line)
    card = fleet.make_card(
        {"id": identity.node_id, "name": name, "key": identity.key.line, "host": where.host,
         "port": port, "user": user, "hostkey": sshd_key.line}
    )  # fmt: skip
    ctx.out(card)
    ctx.out(f"conferência: {fleet.check_code(card)}")
    ctx.out("no outro aparelho: ryx node join CARTÃO --check CONFERÊNCIA --apply --yes")
    ctx.out("mande o cartão por onde quiser; leia a conferência nesta tela, não na mensagem")
    return 0


def _join(args: argparse.Namespace, ctx: Context) -> int:
    """`pair` com os dados do cartão. A conferência cobre a chave, o endereço e a chave do sshd."""
    found = fleet.read_card(args.card)
    if not fleet.same_code(found["card"], args.check):
        raise UserError("a conferência não bate com o cartão. Não pareie: copie o cartão de novo e "
                        "leia a conferência na tela do outro aparelho")  # fmt: skip
    asked = argparse.Namespace(
        peer_id=found["id"], name=args.name or found["name"], pubkey=found["key"],
        pubkey_file=None, fingerprint=mesh.parse_public_key(found["key"]).fingerprint,
        host=found["host"], port=found["port"], user=found["user"], host_key=found["hostkey"],
        host_key_file=None, call_only=args.call_only, accept_revoked_key=args.accept_revoked_key,
        apply=args.apply, yes=args.yes,
    )  # fmt: skip
    code = _pair(asked, ctx)
    if args.apply and args.yes and not args.call_only:
        ctx.out("falta o contrário: mostre o cartão deste aparelho no outro, com ryx node card")
    return code


def _invite(args: argparse.Namespace, ctx: Context) -> int:
    """Mostra o código e pergunta por quem entrou. O sim é de quem está neste terminal."""
    from ryx.network import invite, joining

    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] abrir um convite de 5 minutos na sua rede ({decision.reason})")
        return 0
    if not sys.stdin.isatty():
        raise UserError("o convite pergunta quem pode entrar; rode num terminal ou use o app")
    here = joining.Joining(ctx)
    try:
        now = here.show(args.host)
        ctx.out(f"código: {now['code']}")
        ctx.out("no outro aparelho: app Kraken, Rede, Juntar outro celular; ou ryx node enter")
        asked = False
        while now["state"] in (*joining.LIVE, joining.JOINING):
            if now["state"] == invite.ASKED and not asked:
                asked = True
                again = " (já foi tirado desta rede antes)" if now["returning"] else ""
                ctx.out(f"{now['name']}, em {now['from'] or 'só chama'}{again}, entra? [s/N]")
                sys.stdout.flush()
                typed = sys.stdin.readline()
                here.answer("yes" if typed.strip().lower() in ("s", "sim") else "no")
            time.sleep(0.3)
            now = here.state()
    finally:
        here.close()
    return _joined(ctx, now)


def _enter(args: argparse.Namespace, ctx: Context) -> int:
    from ryx.network import invite, joining

    host, _port, _secret = invite.read_code(args.code)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] entrar na rede do aparelho em {host} ({decision.reason})")
        return 0
    here = joining.Joining(ctx)
    try:
        now = here.enter(args.code)
        ctx.out("agora aceite este aparelho na tela do outro")
        while now["state"] == joining.JOINING:
            time.sleep(0.3)
            now = here.state()
    finally:
        here.close()
    return _joined(ctx, now)


def _joined(ctx: Context, now: dict[str, Any]) -> int:
    from ryx.network import invite, joining

    if now["state"] == joining.JOINED:
        ctx.out(f"{now['name']} está na rede, sem nenhuma permissão; dê com ryx node grant")
        if now["detail"]:
            ctx.out(f"aviso: {now['detail']}")
        return 1 if now["detail"] else 0
    if now["state"] == invite.DENIED:
        ctx.out("recusado; nada mudou")
        return 1
    raise UserError(now["detail"] or "o convite fechou; nada mudou")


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
    peer = mesh.load_peers(ctx.paths).get(args.peer_id)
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
    peers = mesh.load_peers(ctx.paths)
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


def _rpc(args: argparse.Namespace, ctx: Context) -> int:
    """Lado que recebe: o sshd roda isto pelo command= da linha do par. Ignora o comando pedido.

    O par só vê a resposta em JSON. O motivo completo vai para o log deste nó, nunca para o stderr
    da conexão.
    """
    from ryx.modules import server
    from ryx.network import vouch

    caught: list[Exception] = []
    try:
        if args.key is None:
            raise MeshError(
                "linha antiga no authorized_keys, sem a chave: no nó que recebe, pareie de novo"
            )
        with mesh.rpc_slot(ctx.paths, args.peer):
            raw = mesh.read_message(sys.stdin.buffer)
            handlers = mesh_tasks.handlers(
                ctx.paths, __version__, ctx.platform.is_termux, ctx.config.get("worker", "profile")
            )
            handlers |= mesh_help.handlers(ctx.paths)
            handlers |= fleet.handlers(ctx.paths, lambda: server.runit(ctx))
            handlers |= vouch.handlers(ctx)
            reply = mesh.handle_rpc(
                ctx.paths, args.peer, raw, __version__,
                handlers=handlers, key=args.key, on_error=caught.append,
            )  # fmt: skip
    except Exception as exc:
        caught.append(exc)
        reply = mesh.refusal(exc)
    if isinstance(sys.stdout, io.TextIOWrapper):
        # O protocolo é UTF-8, seja qual for o idioma do sshd; surrogate solto do par vira "?".
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ctx.out(json.dumps(reply, ensure_ascii=False, sort_keys=True))
    if not reply["ok"]:
        origin = os.environ.get("SSH_CONNECTION", "local").split(" ")[0]
        why = f"{type(caught[0]).__name__}: {caught[0]}" if caught else reply["error"]
        note(ctx.paths, f"recusado: par {args.peer} de {origin}: {why}")
    return 0 if reply["ok"] else 1


def _call(args: argparse.Namespace, ctx: Context) -> int:
    reply = mesh_tasks.contact(ctx.paths, args.peer_id, args.type)
    if not reply["ok"]:
        raise UserError(f"o par recusou: {mesh.printable(reply.get('error'))}")
    result = reply.get("result")
    if args.json:
        ctx.out(json.dumps(result, sort_keys=True))
    elif isinstance(result, dict):
        for key in sorted(result):
            value = result[key]
            if isinstance(value, dict):
                ctx.out(f"{mesh.printable(key)}:")
                for name in sorted(value):
                    text = "não medido" if value[name] is None else value[name]
                    ctx.out(f"  {mesh.printable(name)}: {mesh.printable(text)}")
                continue
            text = ", ".join(map(str, value)) or "nenhum" if isinstance(value, list) else value
            ctx.out(f"{mesh.printable(key)}: {mesh.printable(text)}")
    return 0


def _grant(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    peer = mesh.load_peers(ctx.paths).get(args.peer_id)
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
        mesh.reach_panel(ctx.paths, ctx.paths.home, args.peer_id, port)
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
            mesh.reach_panel(ctx.paths, ctx.paths.home, args.peer_id, None)
        ctx.out(f"{args.peer_id} não abre mais o painel daqui")
        return 0
    mesh_tasks.deny(ctx.paths, args.peer_id, args.kind)
    ctx.out(f"{args.peer_id} não pode mais rodar {args.kind} neste nó")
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


def _assist(args: argparse.Namespace, ctx: Context) -> int:
    from ryx.modules import ai, server

    brain = _local_brain(ctx, args.brain)
    peers = mesh.load_peers(ctx.paths)
    ready = [p for p in sorted(peers)
             if peers[p]["state"] == "AUTHORIZED" and "endpoint" in peers[p]]  # fmt: skip
    wanted = args.peer_id or ready
    if not wanted or not set(wanted) <= set(ready):
        raise UserError("diga um aparelho pareado e com endereço; veja: ryx node list")
    if args.serve:
        command = server.own_command("node", "assist", *args.peer_id, "--brain", brain, "--yes")
        notes = ["só responde a aparelho seu, com o modelo daqui, e só com folga de bateria"]
        server.host(ctx, "ajudante", command, ctx.paths.home, args.apply, args.yes, notes)
        return 0
    seen: dict[str, Any] = {"at": -MODEL_TTL_S, "names": []}

    def models() -> list[str]:
        if time.monotonic() - seen["at"] > MODEL_TTL_S:
            status = ai.build(ctx, brain, os.environ).probe()
            good = status.state == HEALTHY
            seen["names"] = [status.model or brains.label(brain)] if good else []
            seen["at"] = time.monotonic() if good else -MODEL_TTL_S
        return list(seen["names"])

    def refuse() -> str | None:
        try:
            ai.check_device(ctx, ai.build(ctx, brain, os.environ), args.yes)
        except UserError as exc:
            return str(exc)
        return None

    def facts() -> Any:
        profile = ctx.config.get("worker", "profile")
        return measure_facts(ctx.platform.is_termux, profile, ctx.paths.state_dir, 0)

    def think(messages: list[dict[str, str]], max_tokens: int, system: str) -> str:
        provider = ai.build(ctx, brain, os.environ)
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


def _helpers(_args: argparse.Namespace, ctx: Context) -> int:
    found = mesh_help.helpers(ctx.paths)
    if not found:
        ctx.out("ninguém ajudando agora; no outro aparelho, rode: ryx node assist")
    for item in found:
        power = "na tomada" if item.facts.charging or item.facts.mobile is False else "na bateria"
        ctx.out(f"{item.name}: {', '.join(item.models) or 'sem modelo'}, {power}, "
                f"visto há {item.age_s} s")  # fmt: skip
    return 0


def _check(args: argparse.Namespace, ctx: Context) -> int:
    """Heartbeat sob demanda: um ping por par com endereço. Não há processo em segundo plano."""
    peers = mesh.load_peers(ctx.paths)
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
                detail = f": recusou: {mesh.printable(reply.get('error'))}"
        except mesh.LinkError as exc:
            detail = f": {exc}"
        failed += bool(detail)
        ctx.out(f"{peer_id} {peers[peer_id]['name']} {_presence(ctx, peer_id)}{detail}")
    return 1 if failed else 0


def _diag(args: argparse.Namespace, ctx: Context) -> int:
    return report(ctx, mesh_diag.diagnose(ctx.paths, args.peer_id))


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


def _submit(args: argparse.Namespace, ctx: Context) -> int:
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


def _sync(args: argparse.Namespace, ctx: Context) -> int:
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


def _outbox(_args: argparse.Namespace, ctx: Context) -> int:
    items = mesh_tasks.load_outbox(ctx.paths)
    if not items:
        ctx.out("fila de saída vazia")
    for item in items:
        _show_item(ctx, item)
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
    call.add_argument("type", choices=mesh.READ_TYPES)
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
    "init": _init,
    "identity": _identity,
    "pair": _pair,
    "card": _card,
    "join": _join,
    "invite": _invite,
    "enter": _enter,
    "fleet": _fleet,
    "service": _service,
    "revoke": _revoke,
    "list": _list,
    "rpc": _rpc,
    "call": _call,
    "grant": _grant,
    "deny": _deny,
    "assist": _assist,
    "helpers": _helpers,
    "check": _check,
    "diag": _diag,
    "submit": _submit,
    "sync": _sync,
    "outbox": _outbox,
}


def run(args: argparse.Namespace, ctx: Context) -> int:
    handler = _HANDLERS.get(args.action)
    if handler is None:
        raise UserError(f"ação desconhecida: {args.action}")
    try:
        return handler(args, ctx)
    except MeshError as exc:
        raise UserError(str(exc)) from exc
