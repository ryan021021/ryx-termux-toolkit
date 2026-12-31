# Arquitetura

O `ryx` é um pacote Python só com biblioteca padrão. Um núcleo pequeno (config, caminhos, permissões, backup,
estado, log) e módulos que plugam subcomandos na CLI.

```
cli.main ─► resolve_paths ─► load_settings(config + modules.toml) ─► build_registry ─► argparse ─► módulo.run(args, ctx)
                                                                                       │
                          Context(paths, config, logger, platform, out, config_error) ◄─┘
```

## Grupos (`src/ryx/`)

Cada pasta tem um assunto, e só importa das que vêm antes dela nesta tabela. O desenho está no
[mapa de dependências](DEPENDENCY_MAP.md); onde entra cada coisa nova, em [Como acrescentar](../engineering/EXTENDING.md).

| Pasta | Arquivo | Responsabilidade |
|---|---|---|
| (raiz) | `cli.py` | carrega config, trata erros e define os códigos de saída |
| `core/` | `paths.py`, `config.py`, `settings.py`, `profiles.py` | pastas a partir do ambiente; config em camadas, em que chave desconhecida é erro; perfis de aparelho |
| | `permissions.py` | `Risk` (READ/REVERSIBLE/SENSITIVE), `decide()`, `safe_relative`, `inside` |
| | `state.py`, `locks.py`, `logger.py` | escrita atômica com modo `0600`, travas e log com máscara de segredos |
| | `platform.py`, `capabilities.py` | detecta Termux e Android; estado e frescor de cada capacidade (ADR-0003) |
| | `registry.py`, `commands.py`, `outcome.py` | `ModuleSpec`, `Registry` e `Context`; o `argparse`; `UserError`, `Check` e o código de saída |
| `work/` | `kinds.py`, `taskqueue.py`, `scheduler.py`, `facts.py`, `journal.py` | tipos de tarefa, fila durável, quem pode receber cada uma, medidas do aparelho e o diário |
| `host/` | `services.py`, `hosting.py`, `sshd.py`, `boot.py`, `guard.py` | serviços do runit, ordens neles, o `sshd` e a partida com o celular |
| | `files.py`, `projects.py`, `web.py`, `backup.py`, `appdata.py` | arquivos, projetos no ar, backup com `manifest.json` e dados dos apps |
| | `device.py`, `phones.py`, `processes.py`, `upkeep.py` | que celular é este, a rede dele, processos de `/proc` e manutenção |
| `network/` | `identity.py`, `pairing.py`, `access.py`, `meshstore.py` | o par de chaves, parear e revogar, o `authorized_keys` e os arquivos em disco (ADR-0004) |
| | `wire.py`, `ssh.py`, `mesh_tasks.py`, `dispatch.py`, `fleet.py` | a mensagem e quem a atende, a chamada por SSH, tarefas à distância, permissões e presença |
| | `invite.py`, `joining.py`, `vouch.py`, `qr.py` | entrar por código ou QR, e apresentar um aparelho aos outros (ADR-0033 e 0034) |
| | `guests.py`, `panel_app.py` | sessão do computador e do app no painel (ADR-0019 e 0034) |
| `shop/` | `catalogue.py`, `apps.py` | a vitrine e os conjuntos prontos: só dados (ADR-0017) |
| | `store.py`, `sources.py`, `outside.py`, `repos.py` | apt do Termux, fontes inteiras (ADR-0032), npm e PyPI com versão fixa (ADR-0031) e git |
| `ai/` | `providers.py`, `adapters/` | o contrato de quem fala com uma IA e um arquivo para cada jeito (ADR-0009) |
| | `accounts.py`, `logins.py`, `signin.py`, `brains.py` | contas, login direto e renovação da chave que vence (ADR-0020) |
| | `agents.py`, `templates.py`, `duty.py` | o que é um agente, os modelos prontos e o agente trabalhando (ADR-0018) |
| | `personas.py`, `bot.py`, `telegram.py`, `grok.py`, `colab.py`, `mesh_help.py` | bots (ADR-0015 e 0023) e um aparelho pensando pelo outro (ADR-0021) |
| `ops/` | `always.py`, `doctor.py`, `routines.py`, `summary.py`, `queue.py` | o que junta os assuntos para cuidar do servidor: vigia (ADR-0024), diagnóstico, rotinas e resumo |
| `dashboard/` | `panel.py`, `guard.py` | servidor HTTP do painel, só em `127.0.0.1`; o porteiro confere sessão, `Host`, `Origin`, CSRF e limites (ADR-0012) |
| | `service/` | o que o painel sabe e faz, um arquivo por assunto; `actions.py` é a lista fechada do que ele pode fazer |
| | `control_bot.py` | o bot de controle do Telegram, com o mesmo `Service` |
| `terminal/` | `term.py`, `screen*.py` | o painel em tela cheia no terminal; as seções estão em `screen_map.py` |
| `desktop/` | `remote.py`, `remote_window.py` | túnel e janela no computador (ADR-0034) |
| `modules/` | um arquivo por comando | a linha de comando: recebe os argumentos e chama os grupos |
| `static/` | `panel*.js`, `panel.css`, `panel.html` | a página, um arquivo por assunto; só `panel-hub.js`, o último, roda código ao abrir |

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
