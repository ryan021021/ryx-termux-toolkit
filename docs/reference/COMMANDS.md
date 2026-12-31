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
| `ryx backup create [--path P]... [--apply]` | reversível | backup de `config/`, `state.json`, dos agentes (com arquivos e respostas) e de caminhos extras; contas, bots e variáveis de projeto ficam fora, porque têm senha; a chave privada do nó só entra se `--path` apontar para o próprio arquivo |
| `ryx backup list` | leitura | lista os backups da pasta de backups |
| `ryx backup verify ARQUIVO` | leitura | confere manifesto e SHA-256; sai com 1 se houver problema |
| `ryx backup restore ARQUIVO --to PASTA [--apply]` | reversível | restaura **só dentro** de `PASTA`; recusa conflito |
| `ryx backup restore ... --overwrite --apply --yes` | sensível | sobrescreve o que já existe |
| `ryx backup prune --apply --yes` | sensível | mantém os `backup.keep` mais novos |

## `diagnostics`

| Comando | O que faz |
|---|---|
| `ryx doctor [--json]` | Python, ambiente, comandos (`git`, `ssh`, `curl`), disco, memória, config e estado; com par autorizado no mesh, também a config do `sshd` (senha, teclado interativo com PAM, escuta, chaves); avisa se a chave de um par, mesmo revogado, está no `authorized_keys` fora do bloco do ryx; depois `nó: <estado> (severidade: …)`, com capacidades medidas. Sai com 1 se alguma checagem for FALHA. Com `--json`, acrescenta `node_state` e `severity` |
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

O celular como servidor (ADR-0014). Só no Termux, sem root; precisa de `pkg install termux-services openssh`.

| Comando | Risco | O que faz |
|---|---|---|
| `ryx server status` | leitura | confere sshd na porta `server.ssh_port`, serviços de `server.services` e wake-lock; fora do Termux só avisa |
| `ryx server always` | sensível | confere o que faz o servidor voltar sozinho; com `--apply --yes`, liga o que falta: início com o aparelho, guarda, painel, agentes e bots |
| `ryx server events [--lines N]` | leitura | quedas, voltas, reinícios do aparelho, avisos e quanto tempo ficou no ar |
| `ryx server guard` | fica aberto | olha os serviços, religa o que parou de responder e avisa no Telegram; feita para rodar como serviço |
| `ryx server space` | leitura | o que ocupa o armazenamento |
| `ryx server clean` | sensível | apaga só o que se baixa de novo: pacotes já instalados e sobras do pip e do npm |
| `ryx server phone` | leitura | marca, chip, memória e versões deste celular, e o que pode derrubar o servidor nele |
| `ryx server nightly on` · `ryx server nightly off` | reversível | backup de todo dia, feito pela guarda, na tomada ou com 40% de bateria ou mais |
| `ryx server end PID` | sensível | encerra um processo do Termux; recusa serviço e o que segura o servidor |
| `ryx projects list` | leitura | seus programas no ar |
| `ryx projects deploy NOME ORIGEM [--port N]` | sensível | publica uma pasta ou um repositório `https://`; instala o que ele pede e confere se ficou de pé |
| `ryx projects update NOME` · `ryx projects rollback NOME` | sensível | busca de novo da origem, ou volta à versão anterior |
| `ryx projects search TEXTO` | leitura | procura repositórios públicos; o texto vai ao GitHub, sem conta |
| `ryx projects get URL` | sensível | baixa um repositório `https://` para `~/ryx-git`, sem instalar nem rodar nada dele |
| `ryx projects downloads` | leitura | os repositórios baixados e quais dá para pôr no ar |
| `ryx projects pull NOME` | sensível | busca o que mudou num baixado; mudança sua não é apagada |
| `ryx projects serve NOME` | sensível | instala o que um baixado pede e põe no ar |
| `ryx projects drop NOME` | reversível | manda um baixado para a lixeira |
| `ryx projects env NOME CHAVE [--unset]` | sensível | guarda uma variável; o valor é digitado e não aparece |
| `ryx projects remove NOME` | sensível | tira do ar e apaga as cópias; a pasta de origem fica |
| `ryx projects exec NOME` | fica aberto | é o que o serviço roda; não é para usar à mão |
| `ryx files shelves` · `ryx files list PASTA [CAMINHO]` | leitura | as pastas do servidor e o que há nelas |
| `ryx files put ARQUIVO PASTA [CAMINHO]` | reversível | copia um arquivo para o servidor |
| `ryx files trash PASTA CAMINHO` · `ryx files trashed` · `ryx files restore PASTA ID` | reversível | lixeira: mandar, ver e tirar |
| `ryx files empty` | sensível | apaga de vez o que está na lixeira |
| `ryx server list [--json]` | leitura | serviços cadastrados, estado e se ligam sozinhos |
| `ryx server logs NOME [--lines N]` | leitura | fim do registro, com segredo mascarado |
| `ryx server setup` | sensível | desliga login por senha no SSH, mantém o sshd de pé; recusa se não houver chave autorizada |
| `ryx server create NOME [--dir PASTA] --exec PROGRAMA ...` | sensível | cadastra um programa seu; nasce parado |
| `ryx server start NOME` · `ryx server stop NOME` · `ryx server restart NOME` | sensível | liga, para ou religa, e confere se deu certo |
| `ryx server enable NOME` · `ryx server disable NOME` | sensível | liga, ou não, junto com o supervisor |
| `ryx server remove NOME` | sensível | apaga o cadastro feito pelo ryx; o programa e o registro ficam |
| `ryx server boot status` · `ryx server boot install` · `ryx server boot remove` | sensível; tirar é reversível | script do Termux:Boot que liga o servidor com o aparelho; recusado no perfil `personal` |

Sensível exige `--apply --yes`; sem os dois, só simula. O `--exec` vem por último, porque leva tudo o que vier depois dele.
O programa roda com as permissões do Termux, sem isolamento, e escolhe o próprio endereço: prefira `127.0.0.1`.

Hospedar um site, do começo ao fim:

```sh
ryx server setup --apply --yes
ryx server create site --dir ~/site --apply --yes --exec python -m http.server --bind 127.0.0.1 8080
ryx server start site --apply --yes
ryx server enable site --apply --yes
```

## `automation`

| Comando | Risco | O que faz |
|---|---|---|
| `ryx automation list` | leitura | lista as rotinas e o risco de cada uma |
| `ryx automation run doctor` | leitura | roda o diagnóstico |
| `ryx automation run backup-config [--apply]` | reversível | backup de config e estado |
| `ryx automation run prune-backups [--apply --yes]` | sensível | apaga backups além de `backup.keep` |
| `ryx automation crontab` | leitura | imprime linhas de cron **sugeridas** (não instala) |
| `ryx automation boot status` | leitura | diz se o script de boot do ryx existe e se mudou |
| `ryx automation boot install [--apply --yes]` | sensível | grava `~/.termux/boot/ryx-tasks`, que roda a fila uma vez quando o Android liga |
| `ryx automation boot remove [--apply]` | reversível | apaga esse script |

Cada rotina tem um orçamento (v2.1 §23), mostrado no `list`. Antes de rodar, `run` recusa e explica:
rotina desligada (`enabled`), em pausa (`cooldown_seconds`, contado da última execução gravada, com
sucesso ou falha), fora da tomada ou com carga não medida (`require_charging`) e rotina que usa rede
sem `allow_cellular_data`. Na execução, tenta até `max_attempts` vezes e corta cada tentativa em
`max_runtime_seconds` (onde não há SIGALRM, como no Windows, avisa que o limite não vale). Rotinas
que gravam guardam o último resultado em `state.json`, na chave `automation`; rotinas de leitura não
guardam histórico, então não entram em pausa.

O `boot` só existe no Termux e precisa do app Termux:Boot (da mesma origem do Termux), instalado e aberto uma vez; o ryx
não confere isso. No perfil `personal` a instalação é recusada. O script roda `ryx tasks run --apply` e termina: não segura
o aparelho acordado. Script que não é do ryx, ou que mudou depois, nunca é trocado nem apagado. Detalhes na ADR-0010.

## `tasks`

Fila persistente de tarefas limitadas (v2.1 §7). Estado em `state/tasks.json`, escrita atômica.
Máquina de estados: `CREATED → VALIDATED → QUEUED → RUNNING → SUCCEEDED`, com `FAILED` e `CANCELLED`.

| Comando | Risco | O que faz |
|---|---|---|
| `ryx tasks submit checksum ARQUIVO [--apply]` | reversível | enfileira o SHA-256 de `ARQUIVO`, caminho relativo à pasta de config |
| `ryx tasks submit validate-config ARQUIVO [--apply]` | reversível | enfileira a conferência de `ARQUIVO` (até 8 KiB) como config do ryx; o conteúdo fica guardado na fila |
| `ryx tasks list` | leitura | lista as tarefas, estado, tentativas e erro |
| `ryx tasks show ID` | leitura | mostra a tarefa, o resultado e o histórico de estados |
| `ryx tasks run [--apply]` | reversível | recupera tarefas com lease vencido e roda a fila em ordem de criação |
| `ryx tasks cancel ID [--apply]` | reversível | cancela tarefa que ainda está em `QUEUED` |

Limites: caminho com `..`, absoluto, com barra invertida ou `:` é recusado no envio e de novo na execução (symlink criado
depois não escapa da pasta de config). Arquivo maior que 16 MiB é recusado. Uma tarefa `RUNNING` cujo lease
(60 s para `checksum`, 30 s para `validate-config`) venceu volta à fila com nova tentativa, até 2 tentativas no total; depois vira `FAILED`.
Resultado que chega depois do lease ou depois de uma recuperação é descartado.
Fechar o Termux ou mandar SIGTERM devolve a tarefa à fila na hora (a tentativa conta). Se o Android matar o processo com o
sinal 9, a tarefa volta quando o lease vencer. `tasks.lock` fica sempre no lugar e não trava nada sozinho; só no Windows
pode ser preciso apagá-lo depois de um processo morto.

## `node`

Mesh v1 pelo OpenSSH (ADR-0004). Estado em `state/mesh/` (pasta 0700): chave ed25519 do nó (0600), `node.json`,
`peers.json`, `nonces.json`, `known_hosts` e cópias do `authorized_keys`. Precisa de `ssh-keygen`; receber precisa de
um `sshd` rodando; chamar precisa de `ssh`.

| Comando | Risco | O que faz |
|---|---|---|
| `ryx node init [--apply]` | reversível | gera a identidade do nó (chave ed25519 própria do ryx, separada da sua) |
| `ryx node identity` | leitura | mostra `node_id`, chave, impressão digital e, se achar, a chave de host do `sshd` |
| `ryx node pair ID NOME --pubkey LINHA --fingerprint SHA256:... [--host H --user U --host-key LINHA] [--call-only] [--accept-revoked-key] [--apply --yes]` | sensível | autoriza um par só se a impressão digital digitada bater com a da chave; escreve uma linha `restrict,command="... node rpc --peer ID --key SHA256:..."` num bloco gerenciado do `~/.ssh/authorized_keys`. Recusa se a chave já estiver fora do bloco. Chave de par revogado só volta com `--accept-revoked-key`, além de `--apply --yes`. Com `--call-only`, só este aparelho chama o outro, que não ganha entrada aqui; no Windows é sempre assim |
| `ryx node invite [--host H] [--apply --yes]` | sensível | mostra um código de 5 minutos e pergunta por quem entrou (ADR-0033); também no painel, em Rede |
| `ryx node enter CÓDIGO [--apply --yes]` | sensível | entra na rede de quem mostrou o código; os dois se registram, sem permissão nenhuma |
| `ryx node card [--name N] [--host H]` | leitura | uma linha com tudo o que o outro aparelho precisa para parear, e a conferência; não leva segredo |
| `ryx node join CARTÃO --check CONFERÊNCIA [--name N] [--call-only] [--apply --yes]` | sensível | `pair` a partir do cartão. A conferência é lida na tela do outro e cobre a chave, o endereço e a chave do `sshd` |
| `ryx node fleet [--json]` | leitura | pergunta a todos os pares ao mesmo tempo: medidas e serviços. Quem não responde aparece fora do ar |
| `ryx node service ID start NOME [--apply --yes]` | sensível | liga, para (`stop`) ou religa (`restart`) um serviço de outro aparelho, se ele liberou com `grant ... servicos` |
| `ryx node revoke ID [--apply]` | reversível | marca o par como `REVOKED`, tira a linha dele do bloco e cancela as tarefas dele que estão na fila; avisa se a chave continua fora do bloco. Tarefa já rodando não é interrompida |
| `ryx node list` | leitura | lista pares, estado, impressão digital, endereço, tarefas liberadas e presença |
| `ryx node call ID ping\|status\|capabilities [--json]` | leitura | manda uma mensagem tipada ao par pelo `ssh`, com a chave de host fixada no pareamento |
| `ryx node check [ID]` | leitura | ping em um par, ou em todos os que têm endereço; sai com 1 se algum não responder |
| `ryx node diag ID` | leitura | diz em que ponto a conexão com o par falha: endereço, porta, chave do `sshd` e ping, nesta ordem, e para no primeiro que falhar |
| `ryx node grant ID TIPO [--apply --yes]` | sensível | deixa o par rodar `checksum` (lê arquivos da pasta de config) ou `validate-config` (só o texto que ele mandar) neste nó. `servicos` deixa ver os serviços daqui e ligar, parar ou religar os criados pelo ryx, menos a guarda. `responder` deixa o par pegar perguntas daqui e responder com o modelo dele. `painel` deixa abrir o painel daqui e mandar no servidor inteiro. `apresentar` deixa trazer outro aparelho, já com o painel (ADR-0034) |
| `ryx node deny ID TIPO [--apply]` | reversível | tira a liberação e cancela as tarefas desse tipo que o par deixou na fila |
| `ryx node submit ID checksum ARQUIVO [--apply]` | reversível | pede a tarefa ao par; `ARQUIVO` é relativo à pasta de config **do par**. Sem resposta, fica pendente |
| `ryx node submit ID validate-config ARQUIVO [--apply]` | reversível | manda ao par o conteúdo de `ARQUIVO`, da pasta de config **deste** nó, para ele conferir |
| `ryx node sync [--apply]` | reversível | reenvia os pedidos pendentes, os de prioridade maior primeiro |
| `ryx node outbox` | leitura | lista pedidos pendentes, resultados e falhas |
| `ryx node assist [ID...] [--brain IA] [--serve] [--apply --yes]` | sensível | este aparelho responde perguntas dos outros com um modelo que roda nele; `--serve` deixa como serviço |
| `ryx node helpers` | leitura | quem está ajudando este aparelho agora, do melhor para o pior |
| `ryx node rpc --peer ID --key SHA256:...` | leitura | uso interno: é o comando forçado que o `sshd` roda; lê uma mensagem JSON da entrada, em até 10 s, com no máximo 4 conexões por par. O motivo das recusas fica em `state/rpc.log` |

Limites do RPC: uma mensagem por conexão, até 64 KiB, exatamente os campos `v`, `id`, `ts`, `type` (e
`body`, só em `submit`: `key`, `kind`, `args`); `type` só um dos tipos de `MESSAGE_BODY` em `src/ryx/network/wire.py`; `ts` a até 120 s do relógio local; `id` de uso único por par (repetido é recusado como replay).
O comando que o par pede no `ssh` é ignorado. Par revogado é recusado mesmo que a linha volte ao `authorized_keys`.

Tarefa remota: nada roda sem `ryx node grant` no nó que recebe, e parear de novo ou revogar apaga a liberação. Só
tipo de leitura pode ser liberado. A entrega é pelo menos uma vez: o pedido leva uma chave, e a mesma chave devolve o
registro que já existe em vez de rodar de novo (enquanto estiver entre as últimas 50 terminadas do par). Cada par tem
até 10 tarefas abertas no nó; a fila de saída guarda até 50 pendentes, por 24 h e até 20 envios. Antes de rodar, o nó que recebe confere se aguenta (perfil, memória,
disco, bateria, temperatura e fila, ver `scheduler`) e recusa dizendo o motivo. Pedido que vence depois de algum envio
sai como `EXPIRED` com o aviso de que pode ter rodado. Não há processo em segundo plano: quem reenvia é o `sync`.

Presença: `ONLINE` ou `OFFLINE` só valem por 120 s desde a última tentativa; depois disso, ou sem nenhuma, é `UNKNOWN`.
`ONLINE` quer dizer que o par respondeu, não que está saudável.

Testado com dois nós na mesma máquina (Linux); em aparelho real ainda não foi testado.

## `scheduler`

Escolhe em que nó rodar uma tarefa e diz por quê (ADR-0008). Primeiro elimina quem não pode, depois ordena o resto.

| Comando | Risco | O que faz |
|---|---|---|
| `ryx scheduler facts` | leitura | mostra o que este nó mede e anuncia aos pares; o que não deu para medir sai como `não medido` |
| `ryx scheduler explain validate-config [--share] [--json]` | leitura | lista os nós na ordem de escolha e o motivo de cada exclusão; sai com 1 se nenhum servir |
| `ryx scheduler run validate-config ARQUIVO [--share] [--priority low\|normal\|high] [--apply]` | reversível | confere `ARQUIVO`, da pasta de config deste nó, no melhor nó; se ele não responder, passa ao próximo (até 3) |

Sem `--share`, o conteúdo não sai deste nó e nenhum par é consultado. Com `--share`, entram os pares autorizados que
liberaram o tipo com `ryx node grant`. Se ninguém responder, o pedido fica na fila de saída e o `ryx node sync` reenvia.
`--priority` só muda a ordem desse reenvio.

O perfil em `[worker] profile` diz quanto este aparelho aceita: `personal` (padrão: só tarefa leve, com bateria a partir
de 50% ou na tomada), `worker` ou `dedicated`. Os limites estão na ADR-0008 e ainda não foram calibrados em aparelho.

## `panel`

| Comando | O que faz |
|---|---|
| `ryx panel [--port N]` | abre o painel no navegador deste aparelho, só em `127.0.0.1`, até o Ctrl-C (ADR-0012 e 0019) |
| `ryx panel --terminal` | o mesmo painel em tela cheia no terminal, com toque ou teclado; não abre porta. Atalho: `ryx-tela` |

São 19 seções no navegador e 16 no terminal, em seis grupos: Início, Servidor (serviços, sempre ligado, projetos, arquivos, processos), Loja, IA (contas, agentes, bots, conversa), Rede e Sistema.
O que grava simula primeiro e só vale com a confirmação. O endereço mostrado vale um acesso: para outro navegador, rode de novo.
O que não foi medido aparece como "desconhecido". A chave de uma conta de IA e o token de um bot entram num campo de senha da página e não voltam a aparecer; na tela do terminal, só pelo comando. Cadastrar programa, publicar projeto, parear e restaurar backup ficam só na CLI.
O fundo é o Kraken; troque em Sistema, Imagem de fundo.

## `remote`

No computador, para controlar o celular (ADR-0034). Não abre porta nem roda serviço. Precisa do cliente `ssh`.

| Comando | O que faz |
|---|---|
| `ryx remote window` | janela com os celulares: mostra o QR code para conectar, busca os outros da rede e abre o painel |
| `ryx remote open [NOME]` | abre o painel de um celular; fechar a janela dele fecha o caminho |
| `ryx remote list` | celulares que este computador pode chamar |

O celular precisa ter dado a permissão: o sim na tela dele ao conectar, ou `ryx node grant ID painel --apply --yes`. Convidar, aprovar e
dar permissão não funcionam de longe, só na tela do celular.

## `app`

O painel sempre no ar no celular, sem computador. No Termux:

| Comando | Risco | O que faz |
|---|---|---|
| `ryx app status` | leitura | diz se está no ar |
| `ryx app install` | sensível | deixa o painel no ar, como serviço, em `127.0.0.1:8765` |
| `ryx app open [--browser]` | leitura | dá um endereço de um acesso, por 10 minutos; `--browser` abre direto |
| `ryx app logout` | sensível | tira todos os navegadores que entraram |

Depois de entrar, no Chrome: menu ⋮, Adicionar à tela inicial.

## `store`

A loja: apps do repositório do Termux (ADR-0017) e, com versão fixa, alguns do npm e do PyPI (ADR-0031).

| Comando | Risco | O que faz |
|---|---|---|
| `ryx store list` | leitura | a vitrine e o que já está instalado |
| `ryx store search TEXTO` | leitura | procura em todos os pacotes |
| `ryx store install APP [--serve]` | sensível | mostra o plano e o peso e, com `--apply --yes`, instala; `--serve` já deixa no ar. Repetir atualiza o que veio do npm ou do PyPI |
| `ryx store info APP` | leitura | a ficha: versão, tamanho, site e do que ele depende |
| `ryx store updates` | leitura | o que tem versão nova |
| `ryx store update` | sensível | atualiza tudo junto: no Termux, atualizar um pacote só pode quebrar os outros |
| `ryx store auto on` · `ryx store auto off` | sensível | a guarda atualiza tudo uma vez por dia, na tomada; vem desligado |
| `ryx store sources` | leitura | as fontes de programas e quantos cada uma tem |
| `ryx store source FONTE on` · `ryx store source FONTE off` | sensível | liga ou desliga uma fonte inteira: `grafico`, `comunidade` ou `root` (ADR-0032) |
| `ryx store kits` | leitura | conjuntos prontos de apps |
| `ryx store kit CONJUNTO [--serve]` | sensível | instala o conjunto de uma vez; `--serve` sobe os serviços dele, um por vez, e diz quantos ficaram no ar |
| `ryx store serve APP` | sensível | deixa o app no ar, só neste aparelho; se a porta dele já é de outro programa, vai para uma livre |
| `ryx store remove APP` | sensível | tira do ar e desinstala; os dados ficam |
| `ryx store copy APP` | sensível | copia os dados do app; se estiver no ar, ele para e volta |
| `ryx store copies APP` | leitura | as cópias que existem |
| `ryx store restore APP CÓPIA` | sensível | volta uma cópia; os dados de agora viram outra antes |

## `agents`

IAs que trabalham sozinhas no aparelho, na hora marcada (ADR-0018). Só escrevem texto.

| Comando | Risco | O que faz |
|---|---|---|
| `ryx agents templates` | leitura | os modelos prontos, por assunto, e a fonte que cada um precisa |
| `ryx agents list` | leitura | os seus agentes e quando cada um roda |
| `ryx agents show NOME` | leitura | o pedido e as últimas respostas |
| `ryx agents tools` | leitura | programas de IA instalados e como instalar os outros |
| `ryx agents create NOME --brain IA (--template ID \| --task "pedido") [--reserve IA] [--every MIN \| --at HH:MM \| --event GATILHO] [--source FONTE]... [--daily N] [--save sim] [--telegram sim] --allow sim` | sensível | cria. `IA` é `llama`, `claude`, `colab`, `grok`, `mesh` ou `conta:NOME`; `--reserve` responde se a primeira falhar |
| `ryx agents try --brain IA ... --allow sim` | sensível | as mesmas opções de `create`: roda uma vez, mostra a resposta e não guarda nada |
| `ryx agents edit NOME [opções de create]` | sensível | muda o agente e guarda as respostas dele; IA nova pede `--allow sim` de novo |
| `ryx agents serve` | sensível | deixa os agentes no ar, como serviço |
| `ryx agents run` | rede | fica rodando os agentes em primeiro plano; é o que o serviço usa |
| `ryx agents once NOME` | sensível | roda agora; conta no teto do dia |
| `ryx agents pause NOME` | sensível | deixa de rodar na hora marcada |
| `ryx agents resume NOME` | sensível | volta a rodar |
| `ryx agents remove NOME` | sensível | apaga o agente e as respostas |

Fontes: `aparelho` (medidas e nomes dos serviços), `memoria` (as próprias 3 últimas respostas), `pagina:URL` (só
HTTPS público), `arquivo:NOME` (da pasta dos agentes), `registro:SERVIÇO` e `agente:NOME` (a última resposta de
outro). Gatilhos: `bateria`, `calor`, `disco`, `memoria` e `servico`.

## `accounts`

Contas de IA (ADR-0020): várias ao mesmo tempo, e cada agente ou bot escolhe a sua como `conta:NOME`. No painel,
em **Contas**, é só tocar em Entrar.

| Comando | Risco | O que faz |
|---|---|---|
| `ryx accounts providers` | leitura | os serviços e como entrar em cada um |
| `ryx accounts list` | rede | as contas ligadas, o uso de hoje e o login dos programas |
| `ryx accounts login SERVIÇO [--name NOME] [--limit USD] [--code]` | sensível | `openrouter` entra pelo site deles; `claude`, `codex`, `grok`, `copilot`, `agy` e `opencode` abrem o login oficial do próprio programa, e a conta fica com ele. `kilo` e `pollinations` entram pelo painel. `--code` é o login do Codex por código, para navegador em outro aparelho: só funciona com essa opção ligada na segurança do ChatGPT |
| `ryx accounts open PROGRAMA` | leitura | abre um programa de IA neste terminal; o app usa este comando |
| `ryx accounts connect SERVIÇO [--name NOME] [--url URL] [--key-env VAR] [--model M] [--max-tokens N] [--daily N]` | sensível | liga com uma chave, pedida no terminal sem aparecer; confere pela lista de modelos |
| `ryx accounts models NOME [--find TEXTO] [--free]` | rede | os modelos da conta, grátis primeiro |
| `ryx accounts use NOME [--model M] [--max-tokens N] [--daily N]` | sensível | troca o modelo ou os tetos |
| `ryx accounts remove NOME` | sensível | apaga a conta e a chave deste aparelho |

## `bot`

Bots do Telegram. O de controle só responde a você (ADR-0015); os de IA conversam com quem você convidar (ADR-0023). Passo a passo em [AGENTES.md](../guides/AGENTES.md).

| Comando | Risco | O que faz |
|---|---|---|
| `ryx bot status` | leitura | diz se está configurado; não abre conexão |
| `ryx bot setup` | sensível | pede o token no terminal, confere com o Telegram e reconhece o dono pelo código |
| `ryx bot run` | rede | atende por todos os bots até ser encerrado; um processo por aparelho |
| `ryx bot serve` | sensível | deixa o bot no ar, como serviço |
| `ryx bot brain MODELO --allow sim [--daily N]` | sensível | uma IA responde as mensagens sem barra; `off` desliga |
| `ryx bot remove` | sensível | apaga token e dono do aparelho; o token só deixa de valer no @BotFather |
| `ryx bot list` | leitura | os seus bots de IA, com o uso de hoje |
| `ryx bot styles` | leitura | os jeitos prontos: atendente, professor, programador e outros |
| `ryx bot add NOME` | sensível | liga um bot de IA novo com o token dele, pedido no terminal; nasce parado |
| `ryx bot edit NOME [--brain IA] [--reserve IA] [--style JEITO] [--text "instruções"] [--file NOME] [--daily N] [--guest-daily N] [--power sim] [--allow sim]` | sensível | muda o bot; vale em até 15 segundos |
| `ryx bot invite NOME` | sensível | cria um endereço que vale um dia e uma pessoa |
| `ryx bot dismiss NOME` | sensível | tira todos os convidados |
| `ryx bot drop NOME` | sensível | apaga o bot e o token dele deste aparelho |

No Telegram: `/estado`, `/servicos`, `/registro NOME`, `/tarefas`, e `/ligar`, `/parar` ou `/religar NOME`, que pedem confirmação. `/limpar` esquece a conversa com a IA.

## `ai`

`ryx ai check` — para cada provedor em `ai.providers` (`claude`, `gemini`, `codex`): instalado?, versão e se a
variável de chave existe no ambiente (`sim`/`não`). **Nunca imprime o valor da chave.**

`ryx ai status` — estado de cada adaptador (ADR-0009), medido na hora: `HEALTHY`, `DEGRADED` (modelo carregando),
`AUTHENTICATED` (conta conectada, uso não provado), `DISABLED`, `UNAVAILABLE`, `AUTHENTICATION_REQUIRED`,
`CONFIGURATION_REQUIRED` ou `FAILED`. Não gasta nada.

`ryx ai ask "pergunta" [--adapter llama|colab|claude|grok|mesh|conta:NOME] [--max-tokens N] [--show-think] [--yes] [--share]` — pergunta ao modelo do
`llama-server` que você ligou neste aparelho, ao do seu Colab, ou ao Claude Code. `--show-think` mostra o raciocínio, quando o modelo manda um. `--yes` é exigido em celular de perfil pessoal, ou quando não dá para saber se é móvel.

`ryx ai chat [--adapter llama|colab|grok|mesh|conta:NOME] [--max-tokens N] [--show-think] [--yes] [--share]` — conversa com memória até você sair
(digite `sair`). Nada é gravado: fechou, a conversa acabou. A mais antiga sai quando passa de 64 KiB.

`ryx ai propose "pedido" [--adapter rules|llama|claude] [--yes] [--share]` — sugere uma tarefa e mostra o comando; **não executa nada**.
O `rules`, que é o padrão, entende só `TIPO ARQUIVO`, por exemplo `"checksum config.toml"`.

Para usar o modelo local, instale o llama.cpp, ligue com `llama-server -m MODELO.gguf --host 127.0.0.1 --port 8080` e
ponha na config `[ai]` `adapter = "llama"` e `llama_url = "http://127.0.0.1:8080"`. Se o servidor usar `--api-key`,
exporte a chave em `RYX_LLAMA_API_KEY`. O ryx não baixa modelo.

O adaptador `colab` fala com um modelo que **você** ligou num notebook do Google Colab, por um túnel `https`. O pedido **sai do
aparelho**: cada `ask` ou `chat` exige `--share`.

| Comando | Risco | O que faz |
|---|---|---|
| `ryx ai colab-set --url https://NOME [--token-env VAR] [--model M] [--context N] [--max-tokens N] [--no-opencode] [--apply --yes]` | sensível | guarda endereço, token e modelo em `state/colab.json` (0600, fora do backup). O token é pedido sem aparecer na tela, ou vem da variável cujo **nome** você passar; nunca é argumento. Também aponta o OpenCode para o Colab |
| `ryx ai colab-remove [--apply --yes]` | sensível | apaga endereço e token deste aparelho; no Colab, o token vale até você desligar o notebook |
| `ryx ai opencode-sync [--apply --yes]` | sensível | põe o Colab no `opencode.json` sem mexer em plugins, agentes e permissões; guarda o original uma vez como `opencode.json.antes-ryx` |

O endereço do túnel muda quando o notebook reinicia: rode `colab-set` de novo.

O adaptador `claude` **manda o pedido para fora do aparelho e gasta a sua conta**. Vem desligado. Para ligar, instale e
conecte o Claude Code e ponha na config `[ai]` `claude_max_usd = 0.05`, que é o teto por pergunta pela estimativa do
Claude Code. Cada pedido ainda exige `--share`. Ele responde só texto: não lê arquivos nem roda comandos.

O adaptador `grok` usa a API da xAI com a sua chave. **O pedido sai do aparelho e é cobrado por uso.**

| Comando | Risco | O que faz |
|---|---|---|
| `ryx ai grok-set [--model M] [--max-tokens N] [--daily N] [--key-env VAR]` | sensível | pede a chave sem mostrar e guarda em `state/grok.json` (0600, fora do backup); o teto é de 50 perguntas por dia |
| `ryx ai grok-remove` | sensível | apaga a chave deste aparelho; para cancelar de vez, revogue no site da xAI |

## Configuração

Arquivo `~/.config/ryx/config.toml` (ou `$RYX_HOME/config/config.toml`). Chaves aceitas:

```toml
[core]      log_level = "info"                       # debug|info|warning|error
[backup]    keep = 10
[shell]     theme = "default"                        # e rc_files = ["~/.bashrc"]
[packages]  recommended = ["git", "openssh", "curl", "python", "jq", "nano"]
[server]    ssh_port = 8022                          # e services = ["sshd"]
[ai]        providers = ["claude", "gemini", "codex"]
[worker]    profile = "personal"                     # personal|worker|dedicated
```

`modules.toml` na mesma pasta liga/desliga módulos: `[modules]` com `ai = false`, por exemplo.
Variáveis: `RYX_HOME`, `RYX_RESOURCES`, `RYX_LOG_FILE=1` (grava `ryx.log` em `state/`), `RYX_LOG_FORMAT=json` (log estruturado em JSON com hora, nível, módulo e mensagem mascarada).

