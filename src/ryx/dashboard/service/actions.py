"""As ações do painel (ADR-0012): cada uma é um comando do `ryx` desta lista, e nada fora dela.

- O navegador manda o nome da ação e os campos, nunca um comando. Campo é escolha conferida aqui ou
  texto que não começa com `-`, então não vira opção.
- Quem decide e quem faz é a CLI, num processo à parte: a mesma simulação, a mesma recusa.
- Ação que grava roda primeiro sem `--apply`; o plano que volta vale só para aquele comando e, se a
  simulação sair diferente na hora de confirmar, nada é feito.
- Fica só na CLI o que cadastra programa livre ou autoriza aparelho novo. Segredo (chave de IA,
  token de bot) entra por uma rota própria do painel, no corpo do pedido, e nunca vira argumento.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ryx.ai import accounts, agents, brains, personas, templates
from ryx.core.outcome import UserError
from ryx.core.registry import Context
from ryx.host import appdata, projects, services, web
from ryx.host.backup import list_backups
from ryx.network import dispatch, mesh_tasks, pairing
from ryx.ops import routines
from ryx.shop import repos, sources, store
from ryx.work.kinds import KINDS

LOGINS = ("accounts.login", "accounts.code")
TEXT_RE = re.compile(r"(?!-)[^\x00-\x1f\x7f]{1,200}")
SHAPES = {
    "text": TEXT_RE,
    "long": re.compile(r"(?!-)[^\x00-\x09\x0b-\x1f\x7f]{1,2000}"),
    "time": agents.AT_RE,
    "number": re.compile(r"[1-9][0-9]{0,5}"),
    "model": accounts.MODEL_RE,
    "sources": re.compile(r"[^\x00-\x09\x0b-\x1f\x7f]{1,3000}"),
    "file": agents.FILE_RE,
    "pid": re.compile(r"[1-9][0-9]{0,6}"),
    "task": re.compile(r"[0-9a-f]{12}"),
    "agent": agents.NAME_RE,
    "package": store.PACKAGE_RE,
    "repo": web.URL_RE,
    "service_name": services.NAME_RE,
    "copy": appdata.NAME_RE,
}
ON_OFF = [("on", "Ligado"), ("off", "Desligado")]
YES_NO = [("nao", "Não"), ("sim", "Sim, libero")]


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    source: str  # de onde vêm as escolhas; os de `SHAPES` são digitados
    start: str = ""  # o que já vem escrito
    flag: str = ""  # vira `--flag=valor`; vazio quando o lugar já está no `argv`
    optional: bool = False
    many: bool = False  # uma por linha, repetindo a opção


@dataclass(frozen=True)
class Action:
    id: str
    group: str
    module: str | None
    title: str
    about: str
    argv: tuple[str, ...]
    fields: tuple[Field, ...] = ()
    writes: bool = False
    danger: bool = False
    volatile: bool = False  # a simulação traz medidas, que mudam a cada leitura
    listed: bool = True
    timeout_s: int = 120


PEER = Field("peer", "Aparelho", "peers")
GRANT = Field("kind", "O que ele pode fazer", "grantable")
REMOTE = Field("kind", "Tipo de tarefa", "remote")
FILE = Field("path", "Arquivo da pasta de config", "text", "config.toml")
AGENT = Field("name", "Agente", "agents")
BRAIN = Field("brain", "Quem responde", "brains")
ALLOW = Field("allow", "Pode sair do aparelho, ou rodar modelo pesado aqui?", "yesno")
RESERVE = Field("reserve", "Se ela falhar, quem responde", "brains", "", "--reserve", True)
TELEGRAM = Field("telegram", "Mandar a resposta no seu Telegram?", "yesno")
PERSONA = Field("name", "Bot", "personas")
ACCOUNT = Field("name", "Conta", "accounts")
SHAPE = (
    Field("task", "O pedido", "long", "", "--task", True),
    RESERVE,
    Field("every", "De quanto em quanto tempo", "every", "", "--every", True),
    Field("at", "Ou todo dia neste horário", "time", "", "--at", True),
    Field("event", "Ou quando isto acontecer", "events", "", "--event", True),
    Field("source", "O que ele lê antes, um por linha", "sources", "", "--source", True, True),
    Field("daily", "No máximo por dia", "number", "", "--daily", True),
    Field("save", "Guardar as respostas em arquivo?", "yesno", "", "--save", True),
    Field("telegram", "Mandar no seu Telegram?", "yesno", "", "--telegram", True),
    Field("allow", "Pode sair do aparelho, ou rodar modelo pesado aqui?", "yesno", "nao",
          "--allow", True),
)  # fmt: skip
CLONE = Field("clone", "Repositório baixado", "clones")
PROJECT = Field("project", "Projeto", "projects")
TEMPLATE = Field("template", "Modelo pronto", "templates", "", "--template", True)

_ALL = (
    Action("doctor", "Manutenção", "diagnostics", "Diagnóstico completo",
           "Confere ambiente, disco, memória, config e processos.", ("doctor",)),
    Action("backup.create", "Manutenção", None, "Fazer backup",
           "Guarda a config e os agentes num arquivo com soma de verificação.",
           ("backup", "create"), writes=True, timeout_s=600),
    Action("backup.verify", "Manutenção", None, "Conferir um backup",
           "Relê o arquivo inteiro e compara cada soma.", ("backup", "verify", "{archive}"),
           (Field("archive", "Backup", "backups"),), timeout_s=600),
    Action("backup.prune", "Manutenção", None, "Apagar backups antigos",
           "Fica só com os mais novos, na quantidade da config.", ("backup", "prune"),
           writes=True, danger=True),
    Action("automation.run", "Manutenção", "automation", "Rodar uma rotina",
           "Roda agora, com os limites de tempo e de bateria da rotina.",
           ("automation", "run", "{routine}"), (Field("routine", "Rotina", "routines"),),
           writes=True, timeout_s=900),
    Action("packages.check", "Manutenção", "packages", "Conferir pacotes",
           "Diz o que falta dos pacotes recomendados.", ("packages", "check")),
    Action("packages.install", "Manutenção", "packages", "Instalar o que falta",
           "Baixa da internet os pacotes recomendados que faltam.", ("packages", "install"),
           writes=True, timeout_s=1900),
    Action("shell.install", "Manutenção", "shell", "Instalar atalhos no terminal",
           "Põe o prompt e os atalhos do ryx no .bashrc e no .zshrc.", ("shell", "install"),
           writes=True),
    Action("shell.uninstall", "Manutenção", "shell", "Tirar os atalhos do terminal",
           "Remove só o bloco que o ryx escreveu.", ("shell", "uninstall"),
           writes=True, danger=True),
    Action("server.status", "Servidor", "server", "Conferir o servidor",
           "Olha sshd, serviços, início com o aparelho e wake-lock.", ("server", "status")),
    Action("server.always", "Servidor", "server", "Deixar sempre ligado",
           "Painel, guarda, agentes e bots no ar, voltando sozinhos se caírem ou se o celular "
           "reiniciar.", ("server", "always"), writes=True, danger=True),
    Action("server.phone", "Servidor", "server", "Ver este celular",
           "O aparelho por dentro e o que nele pode derrubar o servidor.", ("server", "phone")),
    Action("server.events", "Servidor", "server", "Ver o que aconteceu",
           "Quedas, voltas, reinícios do aparelho e avisos.", ("server", "events")),
    Action("server.space", "Servidor", "server", "Ver o que ocupa espaço",
           "Soma arquivos, projetos, apps, registros e sobras.", ("server", "space"),
           timeout_s=300),
    Action("server.clean", "Servidor", "server", "Limpar sobras",
           "Apaga só o que se baixa de novo: pacotes já instalados e restos de instalação.",
           ("server", "clean"), writes=True, danger=True, timeout_s=300),
    Action("server.nightly", "Servidor", "server", "Backup de todo dia",
           "A guarda faz um por dia, com o celular na tomada ou com bateria de sobra.",
           ("server", "nightly", "{power}"), (Field("power", "Backup diário", "power"),),
           writes=True),
    Action("server.end", "Servidor", "server", "Encerrar um processo",
           "Só os do Termux, e nunca os que seguram o servidor.", ("server", "end", "{pid}"),
           (Field("pid", "Número do processo", "pid"),), writes=True, danger=True),
    Action("files.empty", "Servidor", "files", "Esvaziar a lixeira",
           "Apaga de vez. Não dá para voltar.", ("files", "empty"), writes=True, danger=True),
    Action("projects.get", "Projetos", "projects", "Baixar do Git",
           "Copia um repositório para este celular. Nada dele é instalado nem executado.",
           ("projects", "get", "{repo}"), (Field("repo", "Endereço https do repositório", "repo"),),
           writes=True, timeout_s=1000),
    Action("projects.pull", "Projetos", "projects", "Buscar o que mudou",
           "Atualiza um repositório baixado. O que você mudou nele não é apagado.",
           ("projects", "pull", "{clone}"), (CLONE,), writes=True, timeout_s=700),
    Action("projects.serve", "Projetos", "projects", "Pôr no ar um baixado",
           "Instala o que ele pede e deixa rodando neste celular, com as permissões do Termux.",
           ("projects", "serve", "{clone}"), (CLONE,), writes=True, danger=True, timeout_s=3600),
    Action("projects.drop", "Projetos", "projects", "Apagar um baixado",
           "Vai para a lixeira. O que já está no ar continua.",
           ("projects", "drop", "{clone}"), (CLONE,), writes=True),
    Action("projects.update", "Projetos", "projects", "Atualizar um projeto",
           "Busca da mesma origem. Se a versão nova não ficar de pé, a anterior volta.",
           ("projects", "update", "{project}"), (PROJECT,), writes=True, danger=True,
           timeout_s=3600),
    Action("projects.rollback", "Projetos", "projects", "Voltar a versão anterior",
           "Põe no ar a versão guardada antes desta.", ("projects", "rollback", "{project}"),
           (PROJECT,), writes=True, danger=True, timeout_s=300),
    Action("projects.remove", "Projetos", "projects", "Tirar um projeto do ar",
           "Apaga as cópias publicadas. A sua pasta de origem fica.",
           ("projects", "remove", "{project}"), (PROJECT,), writes=True, danger=True),
    Action("server.setup", "Servidor", "server", "Preparar o acesso por SSH",
           "Deixa o SSH só com chave e o sshd sempre de pé.", ("server", "setup"),
           writes=True, danger=True),
    Action("server.boot.install", "Servidor", "server", "Ligar junto com o celular",
           "Sobe os serviços quando o Android liga. Precisa do Termux:Boot.",
           ("server", "boot", "install"), writes=True),
    Action("server.boot.remove", "Servidor", "server", "Não ligar junto com o celular",
           "Tira o script de início do servidor.", ("server", "boot", "remove"),
           writes=True, danger=True),
    Action("tasks.submit", "Tarefas", "tasks", "Criar tarefa",
           "Põe na fila uma conferência de arquivo.", ("tasks", "submit", "{kind}", "{path}"),
           (Field("kind", "Tipo", "kinds"), FILE), writes=True),
    Action("tasks.run", "Tarefas", "tasks", "Rodar a fila",
           "Recupera o que foi interrompido e roda tudo o que está esperando.", ("tasks", "run"),
           writes=True, timeout_s=1800),
    Action("tasks.show", "Tarefas", "tasks", "Ver uma tarefa", "Histórico e resultado.",
           ("tasks", "show", "{task}"), (Field("task", "Tarefa", "task"),), listed=False),
    Action("automation.boot.install", "Tarefas", "automation", "Rodar a fila ao ligar",
           "Roda a fila uma vez quando o Android liga. Só no perfil de trabalho.",
           ("automation", "boot", "install"), writes=True),
    Action("automation.boot.remove", "Tarefas", "automation", "Não rodar a fila ao ligar",
           "Tira o script de início da fila.", ("automation", "boot", "remove"),
           writes=True, danger=True),
    Action("scheduler.explain", "Tarefas", "scheduler", "Onde esta tarefa rodaria?",
           "Compara os aparelhos e diz qual seria escolhido e por quê.",
           ("scheduler", "explain", "{kind}"), (Field("kind", "Tipo", "portable"),)),
    Action("scheduler.run", "Tarefas", "scheduler", "Rodar no melhor aparelho",
           "Escolhe entre este e os pareados e roda lá.", ("scheduler", "run", "{kind}", "{path}"),
           (Field("kind", "Tipo", "portable"), FILE), writes=True, volatile=True, timeout_s=300),
    Action("node.init", "Mesh", "node", "Criar a identidade deste aparelho",
           "Gera a chave que os outros vão conferir.", ("node", "init"), writes=True),
    Action("node.identity", "Mesh", "node", "Ver a identidade",
           "Mostra id, chave pública e impressão digital, para parear.", ("node", "identity")),
    Action("node.check", "Mesh", "node", "Medir quem está no ar",
           "Chama cada aparelho pareado e anota quem respondeu.", ("node", "check"),
           timeout_s=300),
    Action("node.diag", "Mesh", "node", "Por que um aparelho não responde?",
           "Diz em que ponto a conexão para.", ("node", "diag", "{peer}"), (PEER,)),
    Action("node.submit", "Mesh", "node", "Mandar tarefa a um aparelho",
           "Pede a tarefa e guarda o resultado aqui.",
           ("node", "submit", "{peer}", "{kind}", "{path}"), (PEER, REMOTE, FILE),
           writes=True, timeout_s=300),
    Action("node.card", "Mesh", "node", "Cartão deste aparelho",
           "Uma linha para colar no outro celular e parear.", ("node", "card")),
    Action("node.fleet", "Mesh", "node", "Ver todos os aparelhos",
           "Bateria, memória e serviços de cada um, agora.", ("node", "fleet"), timeout_s=120),
    Action("node.service", "Mesh", "node", "Comandar serviço de outro aparelho",
           "Liga, para ou religa um serviço do ryx que ele liberou.",
           ("node", "service", "{peer}", "{order}", "{service_name}"),
           (PEER, Field("order", "O que fazer", "order"),
            Field("service_name", "Nome do serviço", "service_name")),
           writes=True, danger=True, timeout_s=60),
    Action("node.sync", "Mesh", "node", "Reenviar pedidos pendentes",
           "Tenta de novo o que não chegou.", ("node", "sync"), writes=True, timeout_s=300),
    Action("node.helpers", "Mesh", "node", "Quem está ajudando agora",
           "Os aparelhos que respondem por este com o modelo deles, do melhor para o pior.",
           ("node", "helpers")),
    Action("node.grant", "Mesh", "node", "Dar uma permissão a um aparelho",
           "Rodar um tipo de tarefa aqui, ou responder perguntas deste com o modelo dele.",
           ("node", "grant", "{peer}", "{kind}"), (PEER, GRANT), writes=True, danger=True),
    Action("node.deny", "Mesh", "node", "Tirar uma liberação",
           "Ele deixa de fazer isso por este aparelho.", ("node", "deny", "{peer}", "{kind}"),
           (PEER, GRANT), writes=True),
    Action("node.revoke", "Mesh", "node", "Tirar um aparelho da rede",
           "Tira a chave dele: não entra mais. Se ele estiver no ar, também tira este de lá.",
           ("node", "revoke", "{peer}"), (PEER,), writes=True, danger=True),
    Action("ai.status", "IA", "ai", "Testar os modelos agora",
           "Pergunta a cada adaptador ligado se ele responde.", ("ai", "status")),
    Action("ai.check", "IA", "ai", "Ver as IAs instaladas",
           "Lista os programas de IA e se há chave no ambiente.", ("ai", "check")),
    Action("ai.opencode", "IA", "ai", "Apontar o OpenCode para o Colab",
           "Usa no OpenCode o modelo que você ligou no Colab.", ("ai", "opencode-sync"),
           writes=True),
    Action("bot.status", "Bots", "bot", "Ver o bot do Telegram",
           "Diz se está configurado, sem abrir conexão.", ("bot", "status")),
    Action("bot.serve", "Bots", "bot", "Pôr o bot no ar",
           "Fica de pé neste celular e volta sozinho se cair.", ("bot", "serve"), writes=True),
    Action("bot.brain", "Bots", "bot", "Dar uma IA ao bot",
           "Escolhe quem responde as suas mensagens no Telegram.",
           ("bot", "brain", "{brain}", "--allow", "{allow}"), (BRAIN, ALLOW), writes=True),
    Action("bot.off", "Bots", "bot", "Tirar a IA do bot",
           "Os comandos do bot continuam funcionando.", ("bot", "brain", "off"), writes=True),
    Action("agents.create", "Agentes", "agents", "Criar um agente",
           "De um modelo pronto ou com o seu pedido. Roda sozinho, na hora que você escolher.",
           ("agents", "create", "{name}", "--brain", "{brain}"),
           (Field("name", "Nome", "agent"), BRAIN, TEMPLATE, *SHAPE), writes=True),
    Action("agents.try", "Agentes", "agents", "Testar antes de criar",
           "Roda uma vez e mostra a resposta, sem guardar nada.",
           ("agents", "try", "--brain", "{brain}"), (BRAIN, TEMPLATE, *SHAPE), writes=True,
           listed=False, timeout_s=900),
    Action("agents.edit", "Agentes", "agents", "Mudar um agente",
           "As respostas antigas dele continuam.", ("agents", "edit", "{name}"),
           (AGENT, Field("brain", "Quem responde", "brains", "", "--brain", True), *SHAPE),
           writes=True),
    Action("bot.edit", "Bots", "bot", "Configurar um bot de IA",
           "O jeito dele, quem responde e os tetos.", ("bot", "edit", "{name}"),
           (PERSONA, Field("style", "Jeito", "styles", "", "--style", True),
            Field("text", "Instruções suas", "long", "", "--text", True),
            Field("file", "Arquivo que ele usa como fonte", "file", "", "--file", True),
            Field("brain", "Quem responde", "brains", "", "--brain", True), RESERVE,
            Field("daily", "Perguntas por dia", "number", "", "--daily", True),
            Field("guests", "Por convidado, por dia", "number", "", "--guest-daily", True),
            Field("power", "Atende?", "yesno", "", "--power", True),
            Field("allow", "As conversas podem sair do aparelho, ou o modelo rodar aqui?",
                  "yesno", "nao", "--allow", True)), writes=True),
    Action("bot.invite", "Bots", "bot", "Convidar uma pessoa",
           "Cria um endereço que vale um dia e uma pessoa.", ("bot", "invite", "{name}"),
           (PERSONA,), writes=True),
    Action("bot.dismiss", "Bots", "bot", "Tirar os convidados",
           "Só você volta a falar com o bot.", ("bot", "dismiss", "{name}"), (PERSONA,),
           writes=True),
    Action("bot.drop", "Bots", "bot", "Apagar um bot de IA",
           "O token dele sai deste aparelho.", ("bot", "drop", "{name}"), (PERSONA,),
           writes=True, danger=True),
    Action("accounts.use", "Contas", "accounts", "Trocar o modelo de uma conta",
           "Confere na hora se a conta oferece esse modelo.", ("accounts", "use", "{name}"),
           (ACCOUNT, Field("model", "Modelo", "model", "", "--model", True),
            Field("daily", "Perguntas por dia", "number", "", "--daily", True),
            Field("tokens", "Tamanho da resposta, em tokens", "number", "", "--max-tokens", True)),
           writes=True),
    Action("accounts.models", "Contas", "accounts", "Ver os modelos de uma conta",
           "Pergunta ao serviço, com os grátis primeiro.", ("accounts", "models", "{name}"),
           (ACCOUNT, Field("find", "Com este texto no nome", "text", "", "--find", True))),
    Action("accounts.remove", "Contas", "accounts", "Sair de uma conta",
           "Apaga a chave deste aparelho.", ("accounts", "remove", "{name}"), (ACCOUNT,),
           writes=True, danger=True),
    Action("accounts.login", "Contas", "accounts", "Entrar num programa de IA",
           "O login é no site do programa. A conta fica com ele, não com o ryx.",
           ("accounts", "login", "{program}"), (Field("program", "Programa", "logins"),),
           writes=True, timeout_s=900),
    Action("accounts.code", "Contas", "accounts", "Entrar num programa de IA por código",
           "Para quando o navegador está em outro aparelho. O login é no site do programa.",
           ("accounts", "login", "{program}", "--code"), (Field("program", "Programa", "logins"),),
           writes=True, timeout_s=900),
    Action("agents.once", "Agentes", "agents", "Rodar um agente agora",
           "Não espera a hora marcada. Conta no teto do dia.",
           ("agents", "once", "{name}"), (AGENT,), writes=True, timeout_s=900),
    Action("agents.pause", "Agentes", "agents", "Pausar um agente",
           "Ele deixa de rodar na hora marcada.", ("agents", "pause", "{name}"), (AGENT,),
           writes=True),
    Action("agents.resume", "Agentes", "agents", "Voltar a rodar um agente",
           "Ele volta à hora marcada.", ("agents", "resume", "{name}"), (AGENT,), writes=True),
    Action("agents.remove", "Agentes", "agents", "Apagar um agente",
           "Apaga também as respostas dele.", ("agents", "remove", "{name}"), (AGENT,),
           writes=True, danger=True),
    Action("agents.serve", "Agentes", "agents", "Pôr os agentes no ar",
           "Ficam de pé neste celular, sem depender do computador.", ("agents", "serve"),
           writes=True),
    Action("store.install", "Loja", "store", "Instalar um app",
           "Da vitrine ou qualquer pacote do Termux.", ("store", "install", "{app}"),
           (Field("app", "Nome do app ou pacote", "package"),), writes=True, timeout_s=1900),
    Action("store.start", "Loja", "store", "Instalar e pôr no ar",
           "De uma vez: baixa, instala e deixa aberto só neste aparelho.",
           ("store", "install", "{app}", "--serve"), (Field("app", "App", "web"),), writes=True,
           timeout_s=1900),
    Action("store.copy", "Loja", "store", "Copiar os dados de um app",
           "Guarda tudo o que ele gravou. Se estiver no ar, para e volta.",
           ("store", "copy", "{app}"), (Field("app", "App", "web"),), writes=True, timeout_s=1800),
    Action("store.restore", "Loja", "store", "Voltar uma cópia dos dados",
           "Os dados de agora viram uma cópia antes, para dar para desfazer.",
           ("store", "restore", "{app}", "{copy}"),
           (Field("app", "App", "web"), Field("copy", "Cópia", "copy")), writes=True, danger=True,
           listed=False, timeout_s=1800),
    Action("store.source", "Loja", "store", "Ligar ou desligar uma fonte",
           "Uma fonte traz centenas de programas de uma vez, assinados por quem os monta.",
           ("store", "source", "{source}", "{power}"),
           (Field("source", "Fonte", "sources"), Field("power", "Como fica", "power")),
           writes=True, danger=True, timeout_s=1900),
    Action("store.kit", "Loja", "store", "Instalar um conjunto",
           "Vários apps de uma vez, para um objetivo.", ("store", "kit", "{kit}"),
           (Field("kit", "Conjunto", "kits"),), writes=True, timeout_s=1900),
    Action("store.kit_up", "Loja", "store", "Pôr um conjunto no ar",
           "Instala o que falta e sobe os serviços dele, um por vez.",
           ("store", "kit", "{kit}", "--serve"), (Field("kit", "Conjunto", "servers"),),
           writes=True, timeout_s=2400),
    Action("store.update", "Loja", "store", "Atualizar tudo",
           "Põe os pacotes do Termux na versão mais nova. A config que você mudou fica.",
           ("store", "update"), writes=True, danger=True, timeout_s=1900),
    Action("store.auto", "Loja", "store", "Atualizar todo dia",
           "A guarda atualiza tudo uma vez por dia, com o celular na tomada.",
           ("store", "auto", "{power}"), (Field("power", "Atualização diária", "power"),),
           writes=True, danger=True),
    Action("store.serve", "Loja", "store", "Pôr um app no ar",
           "Vira serviço e abre só neste aparelho.", ("store", "serve", "{app}"),
           (Field("app", "App", "web"),), writes=True, timeout_s=300),
    Action("store.remove", "Loja", "store", "Desinstalar um app",
           "Os dados que ele gravou ficam.", ("store", "remove", "{app}"),
           (Field("app", "Nome do app ou pacote", "package"),), writes=True, danger=True,
           timeout_s=900),
    Action("app.install", "Servidor", "app", "Deixar o painel sempre no ar",
           "O painel vira serviço, para abrir pelo ícone na tela inicial.", ("app", "install"),
           writes=True),
)  # fmt: skip
ACTIONS = {action.id: action for action in _ALL}


def _choices(ctx: Context, source: str) -> list[tuple[str, str]] | None:
    """(valor, texto) de cada escolha; None quando o campo é digitado."""
    if source == "peers":
        peers = pairing.load_peers(ctx.paths)
        return [(i, peers[i]["name"]) for i in sorted(peers) if peers[i]["state"] == "AUTHORIZED"]
    if source == "backups":
        return [(p.name, p.name) for p in reversed(list_backups(ctx.paths))]
    if source in SHAPES:
        return None
    if source == "agents":
        return [(name, name) for name in agents.load(ctx.paths)]
    if source == "brains":
        return brains.options(ctx.paths)
    if source == "personas":
        return [(name, name) for name in personas.load(ctx.paths)]
    if source == "projects":
        return [(name, name) for name in projects.load(ctx.paths)]
    if source == "clones":
        return [(name, name) for name in repos.names(ctx.paths)]
    if source == "accounts":
        return [(name, name) for name in accounts.load(ctx.paths)]
    if source == "grantable":
        words = {
            mesh_tasks.HELP: "Responder por este aparelho, com a IA dele",
            mesh_tasks.SERVICES: "Ver e comandar os serviços daqui",
        }
        return [(name, words.get(name, f"Rodar {name} aqui")) for name in mesh_tasks.grantable()]
    pairs: dict[str, list[tuple[str, str]]] = {
        "yesno": YES_NO,
        "power": ON_OFF,
        "order": [("start", "Ligar"), ("restart", "Religar"), ("stop", "Parar")],
        "sources": [(item.id, item.name) for item in sources.SOURCES if item.package],
        "kits": [(key, kit.name) for key, kit in store.KITS.items()],
        "servers": [(key, kit.name) for key, kit in store.KITS.items() if kit.served],
        "every": list(agents.EVERY.items()),
        "events": list(agents.EVENTS.items()),
        "templates": [(key, item.name) for key, item in templates.TEMPLATES.items()],
        "styles": [(key, item.name) for key, item in personas.STYLES.items()],
        "logins": [(key, x.name) for key, x in accounts.PROGRAMS.items() if x.login and x.device],
        "web": [(app.id, app.name) for app in store.APPS if app.web],
    }
    if source in pairs:
        return pairs[source]
    names: dict[str, Callable[[], Any]] = {
        "remote": mesh_tasks.remote_kinds,
        "portable": dispatch.portable_kinds,
        "kinds": lambda: KINDS,
        "routines": lambda: routines.ROUTINES,
    }
    return [(name, name) for name in sorted(names[source]())]


def catalogue(ctx: Context, flags: Mapping[str, bool]) -> list[dict[str, Any]]:
    """Só o que os módulos ligados aceitam, com as escolhas de agora."""
    found = []
    for action in _ALL:
        if not action.listed or not (action.module is None or flags.get(action.module, False)):
            continue
        fields = []
        for item in action.fields:
            options = _choices(ctx, item.source)
            fields.append(
                {
                    "name": item.name,
                    "label": item.label,
                    "start": item.start,
                    "long": item.source == "long" or item.many,
                    "optional": item.optional,
                    "options": None
                    if options is None
                    else [{"value": value, "text": text} for value, text in options],
                }
            )
        found.append(
            {
                "id": action.id,
                "group": action.group,
                "title": action.title,
                "about": action.about,
                "writes": action.writes,
                "danger": action.danger,
                "fields": fields,
            }
        )
    return found


def build(
    ctx: Context, flags: Mapping[str, bool], name: str, given: Mapping[str, str]
) -> list[str]:
    """Os argumentos do comando, ou o motivo de não rodar."""
    action = ACTIONS.get(name)
    if action is None:
        raise UserError("ação desconhecida")
    if not (action.module is None or flags.get(action.module, False)):
        raise UserError(f"módulo {action.module} desligado em modules.toml")
    names = {item.name for item in action.fields}
    if not {item.name for item in action.fields if not item.optional} <= set(given) <= names:
        raise UserError("faltou preencher um campo")
    values, extra = {}, []
    for item in action.fields:
        value = given.get(item.name, "")
        if item.optional and not value:
            continue
        options = _choices(ctx, item.source)
        shape = SHAPES.get(item.source, TEXT_RE)
        good = shape.fullmatch(value) if options is None else value in dict(options)
        if not good or value.startswith("-"):
            raise UserError(f"{item.label}: valor não aceito")
        if item.flag:  # `--opção=valor` num argumento só: o valor nunca vira outra opção
            parts = value.splitlines() if item.many else [value]
            extra += [f"{item.flag}={part.strip()}" for part in parts if part.strip()]
        else:
            values[item.name] = (
                str(ctx.paths.backup_dir / value) if item.source == "backups" else value
            )
    fixed = [part.format(**values) if part.startswith("{") else part for part in action.argv]
    return [*fixed, *extra]
