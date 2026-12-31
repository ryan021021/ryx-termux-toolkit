# Arquitetura

O `ryx` é um pacote Python só com biblioteca padrão. Um núcleo pequeno (config, caminhos, permissões, backup,
estado, log) e módulos que plugam subcomandos na CLI.

```
cli.main ─► resolve_paths ─► _load(config + modules.toml) ─► build_registry ─► argparse ─► módulo.run(args, ctx)
                                                                                       │
                          Context(paths, config, logger, platform, out, config_error) ◄─┘
```

## Núcleo (`src/ryx/`)

| Arquivo | Responsabilidade |
|---|---|
| `cli.py` | monta o `argparse`, carrega config, trata erros e define os códigos de saída |
| `paths.py` | `Paths` (config/dados/estado/backups) a partir do ambiente; `find_resource` |
| `config.py` | camadas `BUILTIN_DEFAULTS` → `config/default.toml` → `config.toml` do usuário; chave desconhecida é erro |
| `permissions.py` | `Risk` (READ/REVERSIBLE/SENSITIVE), `decide()`, `safe_relative`, `inside` |
| `backup.py` | `.tar.gz` com `manifest.json` + `.sha256`; verificação e restauração segura |
| `state.py` | `state.json` versionado, escrita atômica com modo `0600` |
| `logger.py` | log com máscara de segredos (`redact`) |
| `platform.py` | detecta Termux, Android e shell; `run_text` executa comando com *timeout* |
| `registry.py` | `ModuleSpec`, `Registry`, `Context` e a lista `MODULE_NAMES` |
| `panel.py` | servidor HTTP do painel, só em `127.0.0.1`: sessão, `Host`, `Origin`, CSRF e limites (ADR-0012) |
| `panel_data.py` | o que o painel lê e faz, pelas funções da CLI; usado pela página e pela tela do terminal |
| `panel_actions.py`, `panel_chat.py`, `panel_app.py` | lista fechada de ações, conversa em memória e sessão do app (ADR-0019) |
| `accounts.py`, `logins.py` | contas de IA, login direto e renovação da chave que vence (ADR-0020) |
| `apps/android/` | app que prepara o Termux e mostra o painel (ADR-0029); montado por `scripts/montar_apk.py` |
| `term.py`, `screen.py`, `screen_views.py`, `screen_hub.py`, `screen_more.py` | painel em tela cheia no terminal |
| `catalogue.py` | a vitrine da loja e os conjuntos prontos: só dados (ADR-0017) |
| `store.py`, `sources.py`, `outside.py`, `appdata.py` | o que a loja faz: apt do Termux, fontes inteiras (ADR-0032), npm e PyPI com versão fixa (ADR-0031), dados dos apps (ADR-0030) |
| `agents.py`, `grok.py` | agentes e conta da xAI (ADR-0018) |
| `mesh.py`, `mesh_tasks.py`, `fleet.py` | rede entre aparelhos pelo OpenSSH, permissões por par e presença (ADR-0004) |
| `invite.py`, `joining.py`, `vouch.py`, `qr.py` | entrar por código ou QR, e apresentar um aparelho aos outros (ADR-0033 e 0034) |
| `guests.py`, `remote.py`, `remote_window.py` | painel aberto do computador: sessão por par no celular; túnel e janela no PC (ADR-0034) |
| `processes.py` | processos e uso do processador, de `/proc` |
| `static/` | HTML, CSS e JS do painel, dentro do pacote: `panel.js` (base), `panel-store.js` (loja), `panel-mesh.js` (rede) e `panel-hub.js` (o resto e a partida) |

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
