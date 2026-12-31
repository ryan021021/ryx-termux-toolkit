"""`ryx node`: identidade, pareamento, convite e revogação."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any

from ryx.core.outcome import UserError
from ryx.core.paths import mesh_files
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context
from ryx.host import phones
from ryx.network import access, fleet, mesh_tasks, pairing, ssh
from ryx.network.identity import create_identity, host_key, load_identity, parse_public_key


def _read_line(path: str, what: str) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise UserError(f"não consegui ler {what} em {path}: {exc}") from exc
    return text.strip()


def init(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    current = load_identity(ctx.paths)
    if current is not None:
        ctx.out(f"identidade já existe: {current.node_id} ({current.key.fingerprint})")
        return 0
    if not decision.execute:
        where = mesh_files(ctx.paths).root
        ctx.out(f"[simulação] gerar chave ed25519 do nó em {where} ({decision.reason})")
        return 0
    identity = create_identity(ctx.paths)
    ctx.out(f"nó {identity.node_id} criado")
    ctx.out(f"impressão digital: {identity.key.fingerprint}")
    ctx.out("mostre esta impressão digital no outro aparelho com: ryx node identity")
    return 0


def identity(_args: argparse.Namespace, ctx: Context) -> int:
    identity = load_identity(ctx.paths)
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


def _endpoint(args: argparse.Namespace) -> pairing.Endpoint | None:
    host_key = args.host_key
    if args.host_key_file:
        host_key = _read_line(args.host_key_file, "a chave do sshd")
    given = [args.host, args.user, host_key]
    if not any(given):
        return None
    if not all(given):
        raise UserError("para chamar o par, informe juntos --host, --user e --host-key")
    return pairing.make_endpoint(args.host, args.port, args.user, host_key)


def pair(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    key_text = args.pubkey if args.pubkey else _read_line(args.pubkey_file, "a chave do par")
    plan = pairing.plan_pair(
        ctx.paths, args.peer_id, args.name, key_text, args.fingerprint, _endpoint(args)
    )
    # No Windows o ryx não mexe no sshd: o computador chama os outros, e ninguém entra nele.
    calls_only = args.call_only or os.name == "nt"
    if calls_only and plan.endpoint is None:
        raise UserError("este aparelho só chama: informe --host, --user e a chave do sshd de lá")
    command = None if calls_only else access.forced_command()
    target = access.authorized_keys_path(ctx.paths.home)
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
            ctx.out("  " + access.authorized_line(plan.peer_id, plan.key, command))
        ctx.out(f"[simulação] nada gravado ({decision.reason})")
        return 0
    backup = pairing.apply_pair(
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


def revoke(args: argparse.Namespace, ctx: Context) -> int:
    decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
    peers = pairing.load_peers(ctx.paths)
    if args.peer_id not in peers:
        raise UserError(f"par desconhecido: {args.peer_id}")
    if not decision.execute:
        ctx.out(f"[simulação] revogar {args.peer_id} e tirar a linha dele ({decision.reason})")
        return 0
    tell = ssh.farewell(ctx.paths, args.peer_id)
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


def card(args: argparse.Namespace, ctx: Context) -> int:
    from ryx.host import device
    from ryx.network import pairing
    from ryx.network.identity import load_identity

    identity = load_identity(ctx.paths)
    if identity is None:
        raise UserError("este nó ainda não tem identidade: rode ryx node init --apply")
    sshd_key = host_key(ctx)
    address, mobile_only = device.network()
    user = device.login_name()
    if sshd_key is None or user is None:
        raise UserError("sem sshd este aparelho não recebe; rode antes: ryx server setup")
    if args.host is None and (address is None or mobile_only):
        raise UserError("fora do Wi-Fi não há endereço para os outros; entre na mesma rede, ou "
                        "diga o da sua VPN com --host")  # fmt: skip
    name = args.name or phones.slug(phones.look(ctx.platform))
    port = ctx.config.get("server", "ssh_port")
    where = pairing.make_endpoint(args.host or str(address), port, user, sshd_key.line)
    card = fleet.make_card(
        {"id": identity.node_id, "name": name, "key": identity.key.line, "host": where.host,
         "port": port, "user": user, "hostkey": sshd_key.line}
    )  # fmt: skip
    ctx.out(card)
    ctx.out(f"conferência: {fleet.check_code(card)}")
    ctx.out("no outro aparelho: ryx node join CARTÃO --check CONFERÊNCIA --apply --yes")
    ctx.out("mande o cartão por onde quiser; leia a conferência nesta tela, não na mensagem")
    return 0


def join(args: argparse.Namespace, ctx: Context) -> int:
    """`pair` com os dados do cartão. A conferência cobre a chave, o endereço e a chave do sshd."""
    found = fleet.read_card(args.card)
    if not fleet.same_code(found["card"], args.check):
        raise UserError("a conferência não bate com o cartão. Não pareie: copie o cartão de novo e "
                        "leia a conferência na tela do outro aparelho")  # fmt: skip
    asked = argparse.Namespace(
        peer_id=found["id"], name=args.name or found["name"], pubkey=found["key"],
        pubkey_file=None, fingerprint=parse_public_key(found["key"]).fingerprint,
        host=found["host"], port=found["port"], user=found["user"], host_key=found["hostkey"],
        host_key_file=None, call_only=args.call_only, accept_revoked_key=args.accept_revoked_key,
        apply=args.apply, yes=args.yes,
    )  # fmt: skip
    code = pair(asked, ctx)
    if args.apply and args.yes and not args.call_only:
        ctx.out("falta o contrário: mostre o cartão deste aparelho no outro, com ryx node card")
    return code


def invite(args: argparse.Namespace, ctx: Context) -> int:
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


def enter(args: argparse.Namespace, ctx: Context) -> int:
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
