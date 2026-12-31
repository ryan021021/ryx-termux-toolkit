# Solução de problemas

Comece sempre por `ryx doctor` (ou `ryx doctor --json`) e `ryx info`.

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| `ryx: command not found` | `~/.local/bin` fora do `PATH` | acrescente ao `PATH` ou use `python -m ryx` |
| `externally-managed-environment` no `install.sh` | Python do sistema protegido (Debian, Ubuntu e outros) | instale dentro de um venv; ou, por sua conta e risco, `RYX_PIP_ARGS=--break-system-packages sh install.sh`, e use a mesma variável no `uninstall.sh` |
| `erro: o pip falhou` sem internet | o pip baixa o `setuptools` para montar o pacote | ligue a internet; a instalação anterior continua como estava |
| `há outro ryx na frente` no `install.sh` | outra cópia do ryx vem antes no `PYTHONPATH` | tire essa pasta do `PYTHONPATH` e rode de novo |
| `a última instalação foi interrompida` no `verify-install.sh` | o `install.sh` parou no meio | rode `sh install.sh` de novo; ele completa o que faltou |
| `o seu ... tinha mudado; guardei em ....ryx-bak` | você editou um arquivo copiado pelo `install.sh` | copie de volta o que quiser; o `.ryx-bak` nunca é apagado pelo ryx |
| `remoção incompleta` no `uninstall.sh` | config inválida, marcador quebrado ou falha do pip | siga o aviso: ele diz o arquivo e o trecho a apagar à mão |
| `erro: ... chave desconhecida` | `config.toml` com chave que não existe | corrija a chave; o `ryx doctor` ainda roda e mostra o erro |
| `erro: módulo desconhecido` | nome errado em `modules.toml` | use os nomes de `ryx modules` |
| Template ou tema não encontrado | recursos não foram copiados | rode `sh install.sh --no-pip` ou defina `RYX_RESOURCES` |
| `shell install` diz que o marcador está quebrado | só um dos marcadores `# >>> ryx >>>` / `# <<< ryx <<<` existe | corrija à mão; o `ryx` não grava nada nesse estado |
| `packages install` não faz nada | fora do Termux, ou sem `--apply` | confira `ryx info`; sem `--apply` é só simulação |
| `backup restore` recusa | conflito com arquivo existente, ou caminho inseguro no backup | restaure em pasta vazia; `--overwrite --apply --yes` só se tiver certeza |
| `backup verify` falha | arquivo truncado, adulterado ou sem o `.sha256` ao lado | recrie o backup; não restaure um arquivo que não passa |
| Disco < 100 MB no `doctor` | pouco espaço | libere espaço; `ryx backup prune --apply --yes` remove backups antigos |
| `ryx server status` só avisa | não está no Termux | esperado; o módulo só inspeciona o Termux |
| O Termux some com `[Process completed (signal 9)]` | o Android 12+ encerra processos quando há muitos (32 somando todos os apps) ou uso alto de CPU | abra de novo e rode `ryx tasks run --apply`: a tarefa cortada volta à fila quando o prazo dela vence |
| Saída 1 num script | alguma checagem do `doctor` é FALHA | leia a linha `[FALHA]`; use `--json` para tratar |

## Isolar para testar

```sh
export RYX_HOME="$(mktemp -d)"     # config, dados, estado e backups ficam aqui
RYX_LOG_FILE=1 ryx doctor          # grava o log em $RYX_HOME/state/ryx.log
```

Nada fora de `RYX_HOME` é tocado, exceto o `.bashrc` quando você usa `shell install --apply`.

## Pedindo ajuda

Abra uma issue com `ryx --version`, a saída de `ryx info`, o comando executado e a mensagem de erro.
**Não cole chaves, tokens ou o conteúdo do seu `.bashrc`.** Vulnerabilidade: veja [SECURITY.md](../../SECURITY.md).
