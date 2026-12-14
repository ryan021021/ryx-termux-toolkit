# Comandos

Convenções: comando que grava é **simulação** sem `--apply`; ação sensível exige `--apply --yes`.
Códigos de saída: `0` ok · `1` falha ou erro do usuário (`erro: ...` no stderr) · `2` uso incorreto · `130` Ctrl-C.

| Flag global | Efeito |
|---|---|
| `--version` | imprime `ryx X.Y.Z` |
| `-h`, `--help` | ajuda (também em cada subcomando) |

## Núcleo

| Comando | Risco | O que faz |
|---|---|---|
| `ryx modules` | leitura | lista módulos, estabilidade e se estão ligados |
| `ryx backup create [--path P]... [--apply]` | reversível | backup de `config/`, `state.json` e caminhos extras |
| `ryx backup list` | leitura | lista os backups da pasta de backups |
| `ryx backup verify ARQUIVO` | leitura | confere manifesto e SHA-256; sai com 1 se houver problema |
| `ryx backup restore ARQUIVO --to PASTA [--apply]` | reversível | restaura **só dentro** de `PASTA`; recusa conflito |
| `ryx backup restore ... --overwrite --apply --yes` | sensível | sobrescreve o que já existe |
| `ryx backup prune --apply --yes` | sensível | mantém os `backup.keep` mais novos |

## `diagnostics`

| Comando | O que faz |
|---|---|
| `ryx doctor [--json]` | Python, ambiente, comandos (`git`, `ssh`, `curl`), disco, memória, config e estado; depois `nó: <estado> (severidade: …)`, com capacidades medidas. Sai com 1 se alguma checagem for FALHA. Com `--json`, acrescenta `node_state` e `severity` |
| `ryx info` | versão, plataforma e as pastas em uso |

Limites: disco livre < 100 MB = FALHA, < 500 MB = aviso; memória disponível < 200 MB = aviso.

## `shell`

`ryx shell status|install|uninstall [--shell bash|zsh] [--theme NOME] [--apply]`

Grava/remove o bloco entre `# >>> ryx >>>` e `# <<< ryx <<<` em `~/.bashrc` (padrão `shell.rc_files`).
Faz backup antes de gravar, não mexe fora do bloco e repetir o comando não muda nada. Temas: `default`, `minimal`.
Marcador quebrado no arquivo é erro (nada é gravado).

## `packages`

`ryx packages check [--add PACOTE]...` · `ryx packages install [--add PACOTE]... [--apply]`

Confere com `dpkg-query`; `install` roda `pkg install -y <faltantes>` **só no Termux** e só com `--apply`.
Nomes de pacote seguem `^[a-z0-9][a-z0-9+.-]{0,63}$`.

## `server`

`ryx server status` — sshd na porta `server.ssh_port`, serviços runit de `server.services` e `termux-wake-lock`.
Só leitura. Fora do Termux só avisa.

## `automation`

| Comando | Risco | O que faz |
|---|---|---|
| `ryx automation list` | leitura | lista as rotinas e o risco de cada uma |
| `ryx automation run doctor` | leitura | roda o diagnóstico |
| `ryx automation run backup-config [--apply]` | reversível | backup de config e estado |
| `ryx automation run prune-backups [--apply --yes]` | sensível | apaga backups além de `backup.keep` |
| `ryx automation crontab` | leitura | imprime linhas de cron **sugeridas** (não instala) |

Cada rotina tem um orçamento (v2.1 §23), mostrado no `list`. Antes de rodar, `run` recusa e explica:
rotina desligada (`enabled`), em pausa (`cooldown_seconds`, contado da última execução gravada, com
sucesso ou falha), fora da tomada ou com carga não medida (`require_charging`) e rotina que usa rede
sem `allow_cellular_data`. Na execução, tenta até `max_attempts` vezes e corta cada tentativa em
`max_runtime_seconds` (onde não há SIGALRM, como no Windows, avisa que o limite não vale). Rotinas
que gravam guardam o último resultado em `state.json`, na chave `automation`; rotinas de leitura não
guardam histórico, então não entram em pausa.

## `tasks`

Fila persistente de tarefas limitadas (v2.1 §7). Estado em `state/tasks.json`, escrita atômica.
Máquina de estados: `CREATED → VALIDATED → QUEUED → RUNNING → SUCCEEDED`, com `FAILED` e `CANCELLED`.

| Comando | Risco | O que faz |
|---|---|---|
| `ryx tasks submit checksum ARQUIVO [--apply]` | reversível | enfileira o SHA-256 de `ARQUIVO`, caminho relativo à pasta de config |
| `ryx tasks list` | leitura | lista as tarefas, estado, tentativas e erro |
| `ryx tasks show ID` | leitura | mostra a tarefa, o resultado e o histórico de estados |
| `ryx tasks run [--apply]` | reversível | recupera tarefas com lease vencido e roda a fila em ordem de criação |
| `ryx tasks cancel ID [--apply]` | reversível | cancela tarefa que ainda está em `QUEUED` |

Limites: caminho com `..`, absoluto, com barra invertida ou `:` é recusado no envio e de novo na execução (symlink criado
depois não escapa da pasta de config). Arquivo maior que 16 MiB é recusado. Uma tarefa `RUNNING` cujo lease
(60 s para `checksum`) venceu volta à fila com nova tentativa, até 2 tentativas no total; depois vira `FAILED`.
Resultado que chega depois do lease ou depois de uma recuperação é descartado.
Se `tasks.lock` ficar para trás (processo morto no meio de uma alteração), a fila recusa escrever até você apagá-lo
com a certeza de que nenhum `ryx` está rodando.

## `ai`

`ryx ai check` — para cada provedor em `ai.providers` (`claude`, `gemini`, `codex`): instalado?, versão e se a
variável de chave existe no ambiente (`sim`/`não`). **Nunca imprime o valor da chave.**

## Configuração

Arquivo `~/.config/ryx/config.toml` (ou `$RYX_HOME/config/config.toml`). Chaves aceitas:

```toml
[core]      log_level = "info"                       # debug|info|warning|error
[backup]    keep = 10
[shell]     theme = "default"                        # e rc_files = ["~/.bashrc"]
[packages]  recommended = ["git", "openssh", "curl", "python", "jq", "nano"]
[server]    ssh_port = 8022                          # e services = ["sshd"]
[ai]        providers = ["claude", "gemini", "codex"]
```

`modules.toml` na mesma pasta liga/desliga módulos: `[modules]` com `ai = false`, por exemplo.
Variáveis: `RYX_HOME`, `RYX_RESOURCES`, `RYX_LOG_FILE=1` (grava `ryx.log` em `state/`), `RYX_LOG_FORMAT=json` (log estruturado em JSON com hora, nível, módulo e mensagem mascarada).

