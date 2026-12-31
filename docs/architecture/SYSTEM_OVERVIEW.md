# Arquitetura

O `ryx` é um pacote Python só com biblioteca padrão. Um núcleo pequeno (config, caminhos, permissões, backup,
estado, log) e módulos que plugam subcomandos na CLI.

```
cli.main ─► resolve_paths ─► _load(config + modules.toml) ─► build_registry ─► argparse ─► módulo.run(args, ctx)
                                                                                       │
                          Context(paths, config, logger, platform, out, config_error) ◄─┘
```

## Grupos (`src/ryx/`)

Cada pasta tem um assunto, e só importa das que vêm antes dela nesta tabela. As exceções e o desenho estão no
[mapa de dependências](DEPENDENCY_MAP.md); onde pôr um arquivo novo, em
[Estrutura do repositório](../engineering/REPOSITORY_STRUCTURE.md).

| Pasta | Arquivo | Responsabilidade |
|---|---|---|
| (raiz) | `cli.py` | monta o `argparse`, carrega config, trata erros e define os códigos de saída |
| `core/` | `paths.py`, `config.py` | pastas a partir do ambiente; config em camadas, em que chave desconhecida é erro |
| | `permissions.py` | `Risk` (READ/REVERSIBLE/SENSITIVE), `decide()`, `safe_relative`, `inside` |
| | `state.py`, `locks.py`, `logger.py` | escrita atômica com modo `0600`, travas e log com máscara de segredos |
| | `platform.py`, `capabilities.py` | detecta Termux e Android; estado e frescor de cada capacidade (ADR-0003) |
| | `registry.py`, `outcome.py` | `ModuleSpec`, `Registry` e `Context`; `UserError`, `Check` e o código de saída |
| `work/` | `taskqueue.py`, `scheduler.py`, `facts.py`, `journal.py` | fila durável, quem pode receber cada tarefa, medidas do aparelho e o diário |
| `network/` | `mesh.py`, `mesh_tasks.py`, `dispatch.py`, `fleet.py`, `mesh_help.py` | rede pelo OpenSSH, permissões por par, tarefas à distância e presença (ADR-0004) |
| | `invite.py`, `joining.py`, `vouch.py`, `qr.py` | entrar por código ou QR, e apresentar um aparelho aos outros (ADR-0033 e 0034) |
| | `guests.py`, `panel_app.py` | sessão do computador e do app no painel (ADR-0019 e 0034) |
| `host/` | `services.py`, `always.py`, `guard.py`, `boot.py` | serviços do runit, vigia e partida com o celular (ADR-0024) |
| | `files.py`, `projects.py`, `web.py`, `backup.py`, `appdata.py` | arquivos, projetos no ar, backup com `manifest.json` e dados dos apps |
| | `phones.py`, `processes.py`, `upkeep.py` | que celular é este, processos de `/proc` e manutenção |
| `shop/` | `catalogue.py`, `apps.py` | a vitrine e os conjuntos prontos: só dados (ADR-0017) |
| | `store.py`, `sources.py`, `outside.py`, `repos.py` | apt do Termux, fontes inteiras (ADR-0032), npm e PyPI com versão fixa (ADR-0031) e git |
| `ai/` | `providers.py`, `brains.py`, `accounts.py`, `logins.py` | provedores, contas, login direto e renovação da chave que vence (ADR-0020) |
| | `agents.py`, `personas.py`, `bot.py`, `telegram.py`, `grok.py`, `colab.py` | agentes com hora marcada e bots (ADR-0015, 0018 e 0023) |
| `dashboard/` | `panel.py` | servidor HTTP do painel, só em `127.0.0.1`: sessão, `Host`, `Origin`, CSRF e limites (ADR-0012) |
| | `panel_data.py`, `panel_actions.py`, `panel_chat.py` | o que o painel lê, a lista fechada do que ele faz e a conversa em memória |
| `terminal/` | `term.py`, `screen*.py` | o painel em tela cheia no terminal |
| `desktop/` | `remote.py`, `remote_window.py` | túnel e janela no computador (ADR-0034) |
| `modules/` | um arquivo por comando | a linha de comando: recebe os argumentos e chama os grupos |
| `static/` | `panel*.js`, `panel.css`, `panel.html` | a página: `panel.js` (base), `panel-store.js`, `panel-mesh.js` e `panel-hub.js` (o resto e a partida) |

Fora do pacote: `apps/android/` é o app que prepara o Termux e mostra o painel (ADR-0029), montado por
`scripts/montar_apk.py`; `apps/pc/` é o instalador do Windows, montado por `scripts/montar_pc.py`.

## Módulos (`src/ryx/modules/`)

Cada módulo expõe `SPEC` (nome, resumo, estabilidade), `add_parser(subparsers)` e `run(args, ctx) -> int`.
O módulo recebe o `Context`; ele **não** lê variável de ambiente nem toca o `HOME` por conta própria, o que
deixa tudo testável com `tests/helpers.make_ctx`. Funções puras e dependências injetadas (`which`, `runner`,
`connect`, `disk_usage`) permitem testar sem Termux.

## Decisões

1. **Simulação por padrão.** `decide(risk, apply, yes)` é o único ponto que autoriza gravar; ver
   [SECURITY.md](../security/SECURITY.md).
2. **Config fechada.** Chave desconhecida falha cedo; o `doctor` ainda roda e mostra o erro.
3. **Rotinas fechadas.** `automation` executa só funções embutidas; config não vira comando.
4. **Recursos fora do pacote.** `templates/` e `config/` são copiados para a pasta de dados pelo `install.sh`
   (ou achados via `RYX_RESOURCES`, ou na árvore do código). O pacote pip não os carrega.
   A exceção são os arquivos do painel (`static/`), que vão no pacote por serem código da mesma versão.
5. **Escrita atômica.** Estado, `.bashrc` e arquivos restaurados usam arquivo temporário + `os.replace`.

## Pastas em disco

| O quê | Padrão | Com `RYX_HOME=/x` |
|---|---|---|
| config do usuário | `~/.config/ryx/` | `/x/config/` |
| recursos copiados | `~/.local/share/ryx/` | `/x/data/` |
| estado e log | `~/.local/state/ryx/` | `/x/state/` |
| backups | `~/.local/share/ryx/backups/` | `/x/backups/` |

`XDG_CONFIG_HOME`, `XDG_DATA_HOME` e `XDG_STATE_HOME` são respeitados quando `RYX_HOME` não está definido.
Ordem de busca de recursos: `RYX_RESOURCES`, depois a pasta de dados, depois a árvore do código.
