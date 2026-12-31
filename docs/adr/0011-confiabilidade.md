# ADR-0011: Confiabilidade: na dúvida, o pedido fica pendente e a tarefa pode repetir

Estado: ACEITA para o Linux (26/12/2026). Implementado e testado no Linux, com os dois nós na mesma máquina; em aparelho, NOT RUN.

## Contexto

A v2.1 §18 (fase 6) pede lease persistente, reconciliação, idempotência, checkpoint, backup e restauração, recuperação do
coordenador, injeção de falha e autocura limitada. A saída é: cenários de falha suportados passam de forma repetível,
inclusive perda do coordenador e queda de rede.

**Exceção à ordem das fases:** a fase 6 foi aberta no Linux a pedido do mantenedor em 26/12/2026, antes de as fases 2 e 5
cumprirem a saída. Ela segue **não concluída** enquanto não rodar em dois aparelhos reais.

"Coordenador" aqui é o nó que chamou o comando e guarda o pedido na fila de saída. Não há coordenador fixo, eleição nem
processo residente.

## O que o ryx garante

| Situação | Garantia | Condição |
|---|---|---|
| Execução de tarefa | **pelo menos uma vez, com limite de tentativas**; nunca exatamente uma | só tarefa de leitura, então repetir não muda nada |
| Mesmo pedido, mesma chave | devolve o registro que já existe, sem rodar de novo | a chave ainda está na fila do par: até 50 terminadas por par, na ordem de chegada |
| Entrega a um par | até 20 envios em 24 h; depois vira `EXPIRED` e diz que pode ter rodado | alguém precisa chamar `ryx node sync --apply` |
| Gravação cortada ou disco cheio | fica o arquivo inteiro anterior ou o inteiro novo | cada arquivo por si; não há transação entre dois arquivos |
| Dois processos | um por vez em cada fila, com trava do kernel | todos com esta versão; no Windows vale a existência do arquivo |

"Pelo menos uma vez" também tem limite: tarefa que perde todas as tentativas termina `FAILED`, e pedido vencido pode nunca
ter chegado.

## Decisão

1. **Na dúvida, pendente.** Arquivo ilegível, aqui ou no par, não prova que a tarefa falhou. O pedido continua `PENDING` e
   volta a andar depois do conserto, dentro do prazo e do limite de envios.
2. **A trava do mesh é a mesma da fila** (`flock`). A anterior valia pela idade do arquivo: parava o mesh por até 30 s
   depois de um sinal 9, parava sem fim se o relógio voltasse e era tomada de um dono vivo que demorasse.
3. **Quem terminou espera a trava** por até 5 s para gravar o resultado. Antes, uma colisão de instantes jogava fora o
   trabalho feito e prendia a tarefa até o prazo.
4. **Relógio que volta não prende a tarefa.** Se a hora ficar mais de um prazo antes da reivindicação, o lease é dado por
   vencido. Recuo menor é tolerado, porque o dono pode estar vivo.
5. **O conteúdo vai ao disco (`fsync`) antes da troca do arquivo**, no estado, nas filas, no `authorized_keys`, no
   arquivo do shell e no backup.
6. **Autocura só do que se refaz sozinho.** O registro de presença, que vale 2 minutos, recomeça vazio se estragar. Filas,
   pares e nonces nunca são apagados nem consertados pelo ryx: ele recusa, diz qual arquivo e o deixa intacto. Começar
   nonces do zero aceitaria mensagens repetidas.
7. **Revogar de novo termina uma revogação cortada no meio.** Antes, a linha do par ficava no `authorized_keys` e o comando
   respondia "já revogado". O RPC já recusava o par nesse intervalo.
8. **A chave privada do nó não entra no backup de carona numa pasta.** Só se `--path` apontar para o próprio arquivo.

## Nota: par hostil ou revogado

A revisão de segurança de 26/12/2026 mostrou que um par autorizado podia parar ou enganar o outro nó. A ADR-0004 não muda:
o transporte continua sendo o OpenSSH com comando forçado. O que se acrescentou:

1. **A linha diz qual chave entrou** (`--key SHA256:...`), e o RPC confere contra o registro. Sem isso, uma linha antiga que
   voltasse valia pela chave nova. Linha sem `--key` só existe em instalação de desenvolvimento: ela é **recusada**, com
   mensagem que manda parear de novo. Aceitá-la deixaria aberto o caso que a conferência fecha. Qualquer `pair` ou `revoke`
   regrava o bloco inteiro no formato novo.
2. **Cada par tem nome próprio no `known_hosts`** (`HostKeyAlias=ryx-peer-ID`). Por endereço, um par que herdasse o IP de
   outro respondia por ele. Arquivo no formato antigo é refeito a partir do `peers.json`, onde a chave já estava fixada.
3. **Limites do par:** 10 s para a mensagem chegar, 4 conexões por par, 64 KiB por resposta, contados durante a leitura. As
   vagas são travas do kernel, que se soltam se o processo morrer; no Windows não há teto. No `sync`, um par que não responde
   ou que passou de 10 s fica para a próxima rodada; no pior caso segura os outros por esses 10 s mais uma chamada.
4. **A liberação é relida logo antes de executar**, e `revoke` e `deny` cancelam o que estava na fila. Tarefa que já está
   rodando termina: são segundos, e só de leitura.
5. **No `pair`, o registro é gravado por último; no `revoke`, primeiro.** Corte no meio sempre deixa o par sem acesso.
6. **Chave de par revogado pede confirmação própria**, porque o `node_id` é escolhido por quem se apresenta.
7. **O par recebe só motivo escrito para ele.** O detalhe vai para `state/rpc.log`, com no máximo 256 KiB mais uma cópia.

Limites: o ryx procura chave solta em `authorized_keys` e `authorized_keys2` da pasta pessoal, não em outro
`AuthorizedKeysFile`. Ele avisa e não apaga linha que não escreveu. As 4 vagas limitam as mensagens, não as conexões: cada
uma ainda custa um `sshd` e um Python até ser recusada. Quem falha antes do RPC (config inválida neste nó) não deixa linha
no `rpc.log`.

## Backup e recuperação do coordenador

`ryx backup create` guarda a pasta de config e o `state.json`. **Não guarda** a fila (`tasks.json`), a fila de saída
(`mesh/outbox.json`), os pares (`mesh/peers.json`) nem a identidade do nó. Os três primeiros entram com `--path`. A
restauração nunca grava por cima do que está em uso sem ser mandada: escreve em `--to`, e copiar de volta é ato da pessoa,
com o ryx parado.

| Arquivo velho posto de volta | O que acontece |
|---|---|
| `outbox.json` | pedido já feito é reenviado com a mesma chave; o par devolve o registro, sem rodar, enquanto o tiver. Passadas 24 h, vence sem sair |
| `tasks.json` | tarefa já feita pode **rodar de novo**, e as chaves recebidas depois da cópia são esquecidas |
| `nonces.json` | mensagem dos últimos 2 minutos seria aceita outra vez; a chave do pedido ainda evita a segunda execução. Não restaure: sem o arquivo, espere 5 minutos antes de ligar o sshd |
| `peers.json` | **par revogado depois da cópia volta a constar como autorizado**, com as liberações que tinha. A linha dele no `authorized_keys` só volta no próximo `pair` ou `revoke`, que reescreve o bloco. Depois de restaurar, revogue-o de novo antes de qualquer outro comando de pareamento |

Sem o estado, o caminho é criar outra identidade, parear de novo e revogar a antiga nos pares. Os pedidos pendentes se
perdem; o resultado que um par já tem continua na fila dele.

**Fica para o mantenedor decidir:** (a) se fila, fila de saída e pares entram no backup padrão, já que `peers.json` velho
pode devolver acesso; (b) se a chave privada do nó pode ter backup, e protegida como. Nada disso foi implementado.

## Não coberto

- **Exatamente uma vez** e tarefa com efeito: nenhum tipo embutido tem efeito, e o de outro nó é recusado (M6).
  `NEEDS_RECONCILIATION` continua exigido antes do primeiro.
- **Checkpoint:** as tarefas duram segundos e recomeçam do zero. Sem caso de uso, fica fora por enquanto.
- **Reconciliação** é só o reenvio com a mesma chave. Não há comparação de estado entre nós.
- **Queda de energia real:** o `fsync` é testado pela ordem das chamadas, não cortando a energia. NOT VERIFIED.
- Relógio que **adianta** durante a execução: o lease vence e a tarefa termina `FAILED`, mesmo concluída.
- Processo morto no meio de uma gravação deixa um `.state-*.tmp`. O ryx não o lê nem o apaga.
- A fila local não tem limite de histórico; só a de pedidos remotos tem.
- Versão anterior do ryx sobre a mesma pasta não respeita a trava nova do mesh: não rode as duas juntas.

## Evidência

`tests/integration/test_failures.py` (processos reais, sinal 9, sshd local e gravação recusada pelo kernel),
`test_mesh_ssh.py` (sshd fora do ar e de volta), `tests/unit/network/test_mesh_tasks.py::FalhaTest`, `test_taskqueue.py`,
`test_mesh.py`, `test_state.py` e `test_backup.py`. A nota: `test_rpc_cli.py`, `RevogaTest`, `ParHostilTest`,
`test_dispatch.py` e os dois arquivos com sshd real.
