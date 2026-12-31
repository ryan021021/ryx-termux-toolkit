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
| `ai` | detecta CLIs de IA; pergunta ao modelo local e propõe tarefas (ADR-0009) | só a chave que você der | nunca mostra a chave; só sai do aparelho com `claude`, `colab` ou `grok`, desligados por padrão, e com `--share`; não executa o que o modelo sugere |
| `tasks` | fila persistente de tarefas limitadas (`checksum`, `validate-config`), com recuperação após reinício | só com `--apply`; `tasks.json` em `state/` | duas tarefas embutidas, só de leitura; execução síncrona; um escritor por vez (lock `tasks.lock`) |
| `node` | mesh v1 pelo OpenSSH: identidade ed25519, pareamento por impressão digital, revogação, RPC tipado, tarefa remota e fila de saída | só com `--apply`; `pair` (mexe no `~/.ssh/authorized_keys`) e `grant` também com `--yes` | tarefa remota só de leitura, liberada por par e recusada se o aparelho estiver sem folga; reenvio só com `ryx node sync`; testado com dois nós na mesma máquina, não em aparelho |
| `remote` | no computador: conecta por QR code e abre o painel dos celulares por túnel SSH (ADR-0034) | não grava no celular; cria a identidade e a pasta da janela em `state/` | provado do Windows a um Galaxy A15; em Linux só os testes; dois celulares ao mesmo tempo, não |
| `scheduler` | escolhe em que nó rodar uma tarefa portátil e explica a escolha (ADR-0008) | só com `--apply`; conteúdo só sai do nó com `--share` | só `validate-config`; limites não calibrados em aparelho; sem processo em segundo plano |
| `panel` | painel local no navegador e em tela cheia no terminal (ADR-0012 e 0019) | só ação da lista, com simulação e confirmação | só em `127.0.0.1`; segredo, programa novo e pareamento ficam na CLI; navegador do Android não testado |
| `accounts` | contas de IA, com login direto ou chave (ADR-0020) | só com `--apply --yes`; `state/contas.json`, 0600, fora do backup | não testado com conta real |
| `files` | arquivos do servidor em cinco pastas, com envio, download e lixeira | sim, com `--apply` | só grava em `arquivos` e `agentes`; não segue atalho |
| `projects` | baixar do Git (ADR-0028) e pôr programas no ar, com versões e volta automática | sim, com `--apply --yes` | roda código do projeto, sem isolamento; só no Termux |
| `bot` | bots do Telegram: um de controle, só do dono (ADR-0015), e vários de IA com convidados (ADR-0023) | tudo com `--apply --yes`; pelo Telegram, o de controle liga, para e religa serviço já cadastrado, com confirmação | as conversas passam pelo Telegram e pela IA escolhida; não testado com o Telegram real nem em aparelho |
| `store` | loja: apps do Termux para instalar e deixar no ar (ADR-0017) | só com `--apply --yes`, pelo `pkg` | não isola os apps; instalar em aparelho não testado |
| `agents` | agentes de IA por hora, horário ou acontecimento, com fontes escolhidas (ADR-0018 e ADR-0022) | só com `--apply --yes`; `state/agentes.json` e a pasta `agentes` | só escrevem texto; param se o Android fechar o Termux |
| `app` | o painel sempre no ar, com ícone no celular (ADR-0019) | só com `--apply --yes`; `state/painel.json` | só neste aparelho; ícone no Android não testado |

## Como o módulo é escolhido

`registry.MODULE_NAMES` lista os módulos conhecidos. `modules.toml` pode desligar qualquer um (`ai = false`);
nome desconhecido ali é erro de configuração. Módulo desligado não aparece na ajuda nem aceita comando.

## Escrever um módulo novo

1. Crie `src/ryx/modules/<nome>.py` com `SPEC`, `add_parser` e `run(args, ctx)`.
2. Acrescente o nome em `MODULE_NAMES` (`src/ryx/core/registry.py`) e em `config/modules.toml`.
3. Use `permissions.decide` antes de qualquer escrita e injete dependências externas para testar.
4. Escreva testes em `tests/unit/` e, se tocar o CLI, em `tests/integration/`. O teste estático de
   `tests/security/` já cobre `eval`, `exec`, `os.system` e `shell=True`.
