# Módulos

Todos os módulos estão em estágio **experimental** na `0.1.0`. `config/modules.toml` liga e desliga cada um;
`ryx modules` mostra o estado atual.

| Módulo | Para que serve | Grava algo? | Limites conhecidos |
|---|---|---|---|
| `shell` | bloco gerenciado no `.bashrc`/`.zshrc` com atalhos e tema | só com `--apply` (backup antes) | só os temas `default` e `minimal`; arquivos rc vêm de `shell.rc_files` |
| `diagnostics` | `doctor` e `info` | não | checagem de memória e de disco depende do sistema; fora do Termux alguns itens viram aviso |
| `packages` | confere/instala pacotes recomendados | só com `--apply`, só no Termux | usa `dpkg-query` e `pkg`; não resolve conflito de repositório |
| `server` | sshd só com chave, serviços seus no runit, registro e início com o aparelho | sim, com `--apply --yes` | só no Termux; não isola o programa nem limita memória; o Android pode encerrar tudo |
| `automation` | rotinas fechadas (`doctor`, `backup-config`, `prune-backups`) linhas de cron sugeridas e script de boot opcional no Termux | só com `--apply` | não existe agendador próprio; o `crontab` apenas imprime |
| `ai` | detecta CLIs de IA; pergunta ao modelo local e propõe tarefas (ADR-0009) | não | nunca mostra a chave; só sai do aparelho com o adaptador `claude`, desligado por padrão, e com `--share`; não executa o que o modelo sugere |
| `tasks` | fila persistente de tarefas limitadas (`checksum`, `validate-config`), com recuperação após reinício | só com `--apply`; `tasks.json` em `state/` | duas tarefas embutidas, só de leitura; execução síncrona; um escritor por vez (lock `tasks.lock`) |
| `node` | mesh v1 pelo OpenSSH: identidade ed25519, pareamento por impressão digital, revogação, RPC tipado, tarefa remota e fila de saída | só com `--apply`; `pair` (mexe no `~/.ssh/authorized_keys`) e `grant` também com `--yes` | tarefa remota só de leitura, liberada por par e recusada se o aparelho estiver sem folga; reenvio só com `ryx node sync`; testado com dois nós na mesma máquina, não em aparelho |
| `scheduler` | escolhe em que nó rodar uma tarefa portátil e explica a escolha (ADR-0008) | só com `--apply`; conteúdo só sai do nó com `--share` | só `validate-config`; limites não calibrados em aparelho; sem processo em segundo plano |
| `panel` | painel local no navegador (ADR-0012) | só ao cancelar tarefa na fila, com simulação e confirmação | só em `127.0.0.1` e com o comando aberto; sem parear, liberar nem rodar a fila; não testado em aparelho |
| `bot` | bot do Telegram para um dono só (ADR-0015) | `setup` e `remove`, com `--apply --yes`; pelo Telegram, liga, para e religa serviço já cadastrado, com confirmação | as respostas passam pelo Telegram; não testado com o Telegram real nem em aparelho |

## Como o módulo é escolhido

`registry.MODULE_NAMES` lista os módulos conhecidos. `modules.toml` pode desligar qualquer um (`ai = false`);
nome desconhecido ali é erro de configuração. Módulo desligado não aparece na ajuda nem aceita comando.

## Escrever um módulo novo

1. Crie `src/ryx/modules/<nome>.py` com `SPEC`, `add_parser` e `run(args, ctx)`.
2. Acrescente o nome em `MODULE_NAMES` (`src/ryx/registry.py`) e em `config/modules.toml`.
3. Use `permissions.decide` antes de qualquer escrita e injete dependências externas para testar.
4. Escreva testes em `tests/unit/` e, se tocar o CLI, em `tests/integration/`. O teste estático de
   `tests/security/` já cobre `eval`, `exec`, `os.system` e `shell=True`.
