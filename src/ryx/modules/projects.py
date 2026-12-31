"""Seus programas no ar, a partir de uma pasta ou de um repositório (ADR-0026)."""

from __future__ import annotations

import argparse
import getpass
import http.client
import os
import sys
import time
from pathlib import Path

from ryx.core.outcome import UserError, add_apply_flags
from ryx.core.permissions import Risk, decide
from ryx.core.registry import Context, ModuleSpec
from ryx.host import projects, services
from ryx.modules import server
from ryx.shop import repos

SPEC = ModuleSpec("projects", "Git e projetos: baixar, pôr no ar, atualizar e voltar atrás")


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("projects", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="os que estão publicados")
    deploy = actions.add_parser("deploy", help="publica uma pasta ou um repositório https")
    deploy.add_argument("name")
    deploy.add_argument("source", help="pasta deste aparelho ou https://...")
    deploy.add_argument("--port", type=int, choices=range(1024, 65536), metavar="1024-65535")
    add_apply_flags(deploy)
    for name, text in (
        ("update", "busca de novo da mesma origem"),
        ("rollback", "volta para a versão anterior"),
        ("remove", "tira do ar e apaga as cópias; a sua pasta fica"),
    ):
        item = actions.add_parser(name, help=text)
        item.add_argument("name")
        add_apply_flags(item)
    find = actions.add_parser("search", help="procura repositórios no GitHub")
    find.add_argument("text")
    get = actions.add_parser("get", help="baixa um repositório https, sem rodar nada dele")
    get.add_argument("url")
    add_apply_flags(get)
    actions.add_parser("downloads", help="os repositórios baixados")
    for name, text in (
        ("pull", "busca o que mudou num repositório baixado"),
        ("serve", "põe no ar um repositório baixado"),
        ("drop", "manda um repositório baixado para a lixeira"),
    ):
        item = actions.add_parser(name, help=text)
        item.add_argument("name")
        add_apply_flags(item)
    env = actions.add_parser("env", help="guarda uma variável, como uma chave; o valor é digitado")
    env.add_argument("name")
    env.add_argument("key")
    env.add_argument("--unset", action="store_true", help="apaga a variável")
    add_apply_flags(env)
    actions.add_parser("exec", help="vira o programa; é o que o serviço roda").add_argument("name")


def answers(port: int, seconds: float) -> bool:
    """Qualquer resposta HTTP abaixo de 500 serve: página inicial com login também está no ar."""
    limit = time.monotonic() + seconds
    while True:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("GET", "/")
            if connection.getresponse().status < 500:
                return True
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
        if time.monotonic() >= limit:
            return False
        time.sleep(1)


def hands(ctx: Context) -> projects.Hands:
    def restart(name: str) -> None:
        unit, service = server.runit(ctx), projects.service_name(name)
        if service in unit.names():
            unit.act(service, "restart")
            unit.act(service, "enable")
            return
        command = server.own_command("projects", "exec", name)
        server.host(ctx, service, command, ctx.paths.home, True, True, [])

    def alive(name: str) -> bool:
        return server.runit(ctx).info(projects.service_name(name)).state == services.RUNNING

    return projects.Hands(restart, answers, alive, ctx.out)


def _list(ctx: Context) -> int:
    items = projects.overview(ctx.paths)
    unit = server.runit(ctx) if ctx.platform.is_termux else None
    known = unit.names() if unit else []
    for item in items:
        state = "sem serviço"
        if unit and item["service"] in known:
            state = server.STATE_TEXT[unit.info(item["service"]).state]
        where = f", http://127.0.0.1:{item['port']}" if item["web"] else ""
        ctx.out(f"{item['name']}: {state} ({item['kind']}{where})")
        ctx.out(f"  de {item['source']}; {item['versions']} versão(ões) guardada(s)")
    if not items:
        ctx.out("nenhum projeto; veja: ryx projects deploy --help")
    return 0


def _publish(ctx: Context, name: str, source: str, port: int | None, args) -> int:
    kind, where = projects.check_source(source)
    projects.root(ctx.paths, name)
    server.runit(ctx).require()
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] publicar {name} ({decision.reason}):")
        ctx.out(f"  origem: {where}")
        if kind == "pasta":
            found = projects.detect(Path(where))
            ctx.out(f"  tipo: {found.name}")
            for command in found.installs:
                ctx.out(f"  instala com: {' '.join(command[:4])}")
        ctx.out("  o que o projeto instala e roda tem as permissões do Termux, sem isolamento")
        ctx.out("  se a versão nova não ficar de pé, a anterior volta")
        return 0
    item = projects.publish(ctx.paths, name, source, port, hands(ctx))
    ctx.logger.info("projeto %s publicado", name)
    web = item["versions"][-1]["web"]
    end = f"no ar em http://127.0.0.1:{item['port']}" if web else "no ar, sem página"
    ctx.out(f"{name}: {end}")
    return 0


def _env(ctx: Context, args: argparse.Namespace) -> int:
    projects.get(ctx.paths, args.name)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        verb = "apagar" if args.unset else "guardar"
        ctx.out(f"[simulação] {verb} a variável {args.key} de {args.name} ({decision.reason})")
        return 0
    value = None
    if not args.unset:
        value = (
            getpass.getpass("valor (não aparece): ")
            if sys.stdin.isatty()
            else (sys.stdin.readline().rstrip("\r\n"))
        )
    projects.set_variable(ctx.paths, args.name, args.key, value)
    ctx.out("feito; vale quando ele religar: "
            f"ryx server restart {projects.service_name(args.name)} --apply --yes")  # fmt: skip
    return 0


def _search(ctx: Context, text: str) -> int:
    found = repos.search(text)
    for item in found:
        facts = [f"{item['stars']} estrelas" if item["stars"] is not None else "", item["language"]]
        facts += [f"{item['mb']} MB" if item["mb"] else "", "parado" if item["archived"] else ""]
        ctx.out(f"{item['name']} ({', '.join(x for x in facts if x)})")
        if item["about"]:
            ctx.out(f"  {item['about']}")
    ctx.out(f"para baixar: ryx projects get {found[0]['url']} --apply --yes" if found else "nada")
    return 0


def _downloads(ctx: Context) -> int:
    items = repos.overview(ctx.paths)
    for item in items:
        state = f"no ar como {item['project']}" if item["project"] else "baixado"
        can = f"; dá para pôr no ar ({item['kind']})" if item["kind"] else ""
        ctx.out(f"{item['name']}: {state}{'' if item['project'] else can}")
        ctx.out(f"  de {item['source'] or 'origem desconhecida'}")
    if not items:
        ctx.out("nenhum repositório; procure com: ryx projects search TEXTO")
    return 0


def _repo(ctx: Context, args: argparse.Namespace) -> int:
    """Baixar, atualizar e apagar: mexem só na pasta de baixados."""
    decision = decide(
        Risk.REVERSIBLE if args.action == "drop" else Risk.SENSITIVE, args.apply, args.yes
    )
    if args.action == "get":
        url, name = repos.planned(ctx.paths, args.url)
        if not decision.execute:
            ctx.out(f"[simulação] baixar {name} ({decision.reason}):")
            ctx.out(f"  de {url}")
            ctx.out(f"  para {repos.root(ctx.paths) / name}")
            ctx.out("  só copia os arquivos: nada dele é instalado nem executado")
            return 0
        name = repos.get(ctx.paths, args.url)
        ctx.logger.info("repositório %s baixado", name)
        ctx.out(f"{name}: baixado em {repos.root(ctx.paths) / name}")
        item = next(item for item in repos.overview(ctx.paths) if item["name"] == name)
        if item["kind"]:
            ctx.out(f"dá para pôr no ar ({item['kind']}): ryx projects serve {name} --apply --yes")
        else:
            ctx.out("não reconheci um programa para pôr no ar; veja o README dele")
        return 0
    repos.find(ctx.paths, args.name)
    live = next((x["project"] for x in repos.overview(ctx.paths) if x["name"] == args.name), None)
    if args.action == "pull":
        if not decision.execute:
            ctx.out(f"[simulação] buscar o que mudou em {args.name} ({decision.reason})")
            return 0
        changed = repos.pull(ctx.paths, args.name)
        ctx.out(f"{args.name}: {'atualizado' if changed else 'já estava na última versão'}")
        if changed and live:
            ctx.out(f"no ar ainda é a versão de antes; troque com: ryx projects update {live}")
        return 0
    if not decision.execute:
        ctx.out(f"[simulação] {args.name} vai para a lixeira ({decision.reason})")
        if live:
            ctx.out(f"  {live} continua no ar, mas não dá mais para atualizar daqui")
        return 0
    ident = repos.drop(ctx.paths, args.name)
    ctx.out(f"na lixeira; para voltar: ryx files restore {repos.SHELF} {ident} --apply")
    return 0


def _serve(ctx: Context, args: argparse.Namespace) -> int:
    folder, name = repos.find(ctx.paths, args.name), repos.project_name(args.name)
    old = projects.load(ctx.paths).get(name)
    if old is not None and old["source"] != str(folder.resolve()):
        raise UserError(
            f"já há outro projeto {name}; escolha o nome: ryx projects deploy NOME {folder}"
        )
    return _publish(ctx, name, str(folder), old["port"] if old else None, args)


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action == "search":
        return _search(ctx, args.text)
    if args.action == "downloads":
        return _downloads(ctx)
    if args.action in ("get", "pull", "drop"):
        return _repo(ctx, args)
    if args.action == "serve":
        return _serve(ctx, args)
    if args.action == "list":
        return _list(ctx)
    if args.action == "deploy":
        return _publish(ctx, args.name, args.source, args.port, args)
    if args.action == "env":
        return _env(ctx, args)
    if args.action == "exec":
        command, folder, env = projects.prepare_exec(ctx.paths, args.name, os.environ)
        os.chdir(folder)
        os.execvpe(command[0], command, env)  # noqa: S606 — o comando veio do projeto da pessoa
    item = projects.get(ctx.paths, args.name)
    if args.action == "update":
        return _publish(ctx, args.name, item["source"], item["port"], args)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if args.action == "rollback":
        if not decision.execute:
            ctx.out(f"[simulação] voltar {args.name} para a versão anterior ({decision.reason})")
            return 0
        ctx.out(
            f"{args.name}: no ar com a versão {projects.rollback(ctx.paths, args.name, hands(ctx))}"
        )
        return 0
    if not decision.execute:
        ctx.out(f"[simulação] tirar {args.name} do ar e apagar as cópias dele ({decision.reason})")
        return 0
    unit, service = server.runit(ctx), projects.service_name(args.name)
    if service in unit.names():
        if not unit.managed(service):
            raise UserError(f"o serviço {service} mudou depois de cadastrado; não apago")
        unit.remove(service)
    projects.forget(ctx.paths, args.name)
    ctx.out(f"{args.name}: fora do ar; a origem ({item['source']}) ficou como estava")
    return 0
