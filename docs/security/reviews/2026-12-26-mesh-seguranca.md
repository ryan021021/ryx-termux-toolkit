# Revisão de segurança do mesh

**Data:** 2026-12-26  
**Commit revisado:** `2b7197f`  
**Revisor:** agente de IA (Claude Opus 5.6), numa cópia git separada  
**Alvos:** `mesh.py`, `mesh_tasks.py`, `dispatch.py`, `scheduler.py`, `taskqueue.py` (caminho remoto), `locks.py`,
`permissions.py`, `modules/node.py`, `modules/scheduler.py` e a parte do sshd em `modules/server.py` e
`modules/diagnostics.py`

**O que esta revisão é:** a leitura de outro agente de IA, que não escreveu o código e não viu a conversa do autor.
Autor e revisor podem ter os mesmos pontos cegos. **Não substitui revisão humana**, e nada aqui foi testado em
aparelho real. Nenhum código ou teste foi alterado.

---

## 1. Resumo

Nenhum achado crítico ou alto. Um desconhecido na rede não passou do sshd, e um par autorizado não conseguiu shell nem
leitura fora da pasta de config pelo caminho normal. Os problemas estão nas bordas: o que um par autorizado consegue
estragar e casos em que a revogação não é completa.

| # | Gravidade | Achado | Quem explora | Estado |
|---|---|---|---|---|
| A1 | Média | Texto do par chega cru ao terminal em `ryx tasks list` e `show` | par com `checksum` liberado | CONFIRMADO |
| A2 | Média | Resposta hostil derruba quem chama, para o `sync` dos outros pares e gasta memória sem teto | par autorizado com endereço | CONFIRMADO |
| A3 | Média | Dois pares no mesmo endereço: um responde no lugar do outro | par autorizado que controla o endereço | CONFIRMADO |
| A4 | Média | Trava por idade do arquivo pode desfazer uma revogação | ninguém de propósito; suspensão do processo | CONFIRMADO |
| A5 | Média | Chave do par já solta no `authorized_keys` dá shell livre, e revogar não a tira | par cuja chave o dono copiou antes | CONFIRMADO |
| A6 | Média | Conexão parada segura um processo Python sem prazo, mesmo depois da revogação | par autorizado | CONFIRMADO |
| B1 | Baixa | O RPC não sabe com qual chave o par entrou: chave antiga vale pela nova | chave antiga, se a linha voltar | CONFIRMADO |
| B2 | Baixa | Falha ao regravar o `authorized_keys` deixa a revogação pela metade e sem segunda chance | — | CONFIRMADO |
| B3 | Baixa | Exceção não tratada e caminhos do nó enviados ao par | par autorizado | CONFIRMADO |
| B4 | Baixa | Tarefa de par revogado continua na fila, ocupa vaga e ainda roda | par com `checksum` liberado | CONFIRMADO |
| B5 | Baixa | Revogar durante um pedido não impede que ele rode | par com liberação | CONFIRMADO |
| B6 | Baixa | Checagem do sshd diz "senha desligada" quando está ligada | — | CONFIRMADO |
| B7 | Baixa | Chave revogada pode ser pareada com outro id, sem aviso | par revogado que convença o dono | CONFIRMADO |
| B8 | Baixa | As expressões com `$` aceitam uma quebra de linha no fim | — (falha fechada) | CONFIRMADO |
| B9 | Baixa | Link em círculo na pasta de config vira exceção no Python 3.11 e 3.12 | — | CONFIRMADO |

## 2. Método

Leitura do código e, para cada suspeita, um script pequeno com `HOME` e `RYX_HOME` temporários. Os testes com sshd usaram
o OpenSSH 9.6p1 no Linux, em portas altas de `127.0.0.1`, com chaves e configuração temporárias. Python 3.13; o B9 também
em 3.11 e 3.12. Sem rede externa e sem tocar o `~/.ssh` real.

Os testes do mesh que já existiam (`test_mesh`, `test_mesh_tasks`, `test_dispatch`, `test_mesh_ssh`) passam: 110 de 110.
A suíte completa não foi rodada.

- **CONFIRMADO:** reproduzido contra o código.
- **PLAUSÍVEL:** visto na leitura, não reproduzido; o motivo está escrito.
- **DESCARTADO:** tentado, e o controle segurou.

Nas reproduções abaixo, `a` é o nó que recebe, `b` é o par e `CMD` é um comando forçado qualquer.

## 3. Achados de gravidade média

### A1. Texto do par chega cru ao terminal do dono

- **Onde:** `src/ryx/modules/tasks.py:49`, `:60`, `:65` e `:68`. O texto entra por `taskqueue.py:105` (`_relative` não
  recusa caractere de controle) e volta no erro de `taskqueue.py:126`.
- **Cenário:** um par com `checksum` liberado pede um arquivo cujo nome traz sequências de escape. O pedido falha, e o nome
  fica no erro guardado em `tasks.json`. Quando o dono roda `ryx tasks list`, o terminal executa as sequências: muda o
  título, limpa a tela ou mostra linhas falsas. A linha M5 do modelo de ameaças diz que esse texto é limpo; isso vale para
  `ryx node`, não para `ryx tasks`.
- **Reprodução:** `submit` de `checksum` com `{"path": "x\x1b]0;PWN\x07\x1b[2J\nlinha falsa"}` por `ryx node rpc` e depois
  `ryx tasks list`. A saída, em bytes, trouxe `x\x1b]0;PWN\x07\x1b[2J\nlinha falsa` sem alteração.
- **Correção sugerida:** passar por `printable` tudo o que `tasks list` e `tasks show` imprimem de tarefa com `origin`, e
  recusar caminho não imprimível em `_relative`. As duas, porque a fila já gravada pode conter texto assim.

### A2. Resposta hostil derruba quem chama

- **Onde:** `src/ryx/network/mesh.py:101-104` (`_run`), `:725` (`except ValueError`), e quem só trata `LinkError`:
  `mesh_tasks.py:251`, `:425` e `dispatch.py:64`.
- **Cenário:** o par controla tudo o que sai do `ssh`. Três respostas escapam do tratamento:
  1. bytes que não são UTF-8: `UnicodeDecodeError` dentro do `subprocess.run`;
  2. JSON com 12 mil níveis (cabe nos 64 KiB): `RecursionError`;
  3. resposta enorme: o limite de 64 KiB só é conferido depois de guardar tudo na memória.

  Nos dois primeiros casos o comando inteiro cai. No `ryx node sync`, se o pedido ao par hostil vier antes na
  ordem (mais antigo ou com prioridade maior), os pedidos seguintes, de outros pares, não saem. `ryx scheduler explain` e `run` com `--share` também caem.
- **Reprodução:** com um processo que imprime `\377` no lugar do `ssh`, `mesh.call` levanta `UnicodeDecodeError`. Com um
  par hostil e um bom na fila, o bom só recebeu na 21ª rodada, quando o pedido hostil passou dos 20 envios. Com
  300 MB de resposta, o pico de memória de quem chamou foi de 878 MB, antes do erro "resposta grande demais".
- **Correção sugerida:** ler a saída em bytes, com teto durante a leitura, e encerrar o `ssh` ao passar dele. Decodificar e
  interpretar num só lugar, transformando `UnicodeDecodeError`, `ValueError` e `RecursionError` em `LinkError`. O teto
  deve valer também para o stderr.

### A3. Dois pares no mesmo endereço: um responde pelo outro

- **Onde:** `src/ryx/network/mesh.py:491` (`_known_hosts_text`) e `:679` (`UserKnownHostsFile`).
- **Cenário:** o `known_hosts` é um só, indexado por endereço. Se dois pares têm o mesmo `host:porta`, o `ssh` aceita a chave
  de host de qualquer um dos dois. Isso acontece se o roteador reaproveita um IP ou se o par M informa ao dono, no
  pareamento, o endereço de A. Se M também controlar esse endereço na rede, recebe o que era para A e responde com
  resultado falso. O pareamento não avisa, e a resposta não diz qual nó respondeu.
- **Reprodução:** sshd real com a chave de host de M. Só com A pareado: `Host key verification failed`. Depois de parear M
  com o mesmo `127.0.0.1:porta`, `deliver` para A deu `SUCCEEDED`, e M gravou `{'text': 'conteudo para A'}`.
- **Correção sugerida:** usar `HostKeyAlias=ryx-peer-<id>` no `ssh_argv` e gravar o `known_hosts` por esse nome. Cada par
  passa a aceitar só a própria chave.

### A4. A trava por idade do arquivo pode desfazer uma revogação

- **Onde:** `src/ryx/network/mesh.py:212-218` (`_drop_stale_lock`) e `:239` (`unlink` sem conferir o dono).
- **Cenário:** trava com mais de 30 s é apagada mesmo que o dono esteja vivo. O Android suspende processos, e um acerto de
  relógio de mais de 30 s tem o mesmo efeito. Um `ryx node grant` suspenso depois de ler os pares volta e grava a lista
  antiga por cima da revogação feita no intervalo. O par reaparece como `AUTHORIZED`. A linha dele continua fora do
  `authorized_keys`, mas **volta na próxima vez que o dono parear ou revogar qualquer outro par**.
- **Por que média:** o impacto é a perda de uma revogação, mas exige dois comandos do dono ao mesmo tempo e uma suspensão.
  Não achei como um par provocar isso.
- **Reprodução:** `grant` parado antes do `save_peers`, trava com data 31 s atrás, `revoke`, e o `grant` continua:

  ```text
  após revoke: REVOKED
  após o grant voltar: AUTHORIZED liberações ['checksum']
  linha antes False
  linha depois de revogar OUTRO par True
  ```

  Há também a corrida clássica: entre o `stat` e o `unlink`, outro processo troca a trava velha por uma nova, e a nova é
  apagada. Dois processos ficam dentro. Reproduzida interpondo a troca nesse ponto.
- **Correção sugerida:** usar `locks.exclusive` (`flock`), que já existe para a fila e não depende de idade, com as mesmas
  tentativas de espera.

### A5. Chave do par já solta no `authorized_keys`

- **Onde:** `src/ryx/network/mesh.py:357` a `:386` (`plan_pair`) e `:454` (`_write_authorized_keys`): nenhum dos dois olha o resto do
  arquivo.
- **Cenário:** o sshd usa a primeira linha que casa com a chave. Se o dono já tinha copiado a chave do nó (por exemplo com
  `ssh-copy-id`), essa linha sem restrição fica acima do bloco. O pareamento diz "só pode rodar: ryx node rpc", mas o par
  tem shell. A revogação diz que a chave saiu do arquivo, e o shell continua.
- **Reprodução:** com sshd real e a chave solta antes do `pair`, `ssh … "echo LIVRE; id -un"` respondeu `LIVRE` e o usuário.
  Depois de `mesh.revoke`, ainda respondeu `LIVRE`.
- **Correção sugerida:** no `pair`, recusar se o blob da chave aparecer fora do bloco. No `revoke`, revogar e avisar com
  destaque que a chave ainda está em outra linha. O `ryx doctor` pode fazer a mesma checagem.

### A6. Conexão parada segura um processo sem prazo

- **Onde:** `src/ryx/modules/node.py:157` (`sys.stdin.buffer.read` sem limite de tempo).
- **Cenário:** um par autorizado abre conexões e não manda nada. Cada uma mantém um Python vivo. Não há limite de conexões
  por par nem prazo, e a revogação não encerra as que já estão abertas. Num celular isso pode esgotar a memória.
- **Reprodução:** 12 conexões paradas num sshd real. Quinze segundos **depois** de revogar o par, os 12 processos seguiam
  vivos, somando 283 MB de RSS (a soma conta páginas compartilhadas mais de uma vez). Mensagem enviada por uma sessão já
  aberta depois da revogação é recusada: o problema é o recurso, não a permissão.
- **Correção sugerida:** prazo curto de leitura (10 s bastam para 64 KiB) e um teto de RPCs simultâneos por par.

## 4. Achados de gravidade baixa

### B1. O RPC não sabe com qual chave o par entrou

- **Onde:** `src/ryx/network/mesh.py:421` (a linha leva só `--peer ID`) e `:628` (o RPC só confere o id).
- **Cenário:** o dono troca a chave de um par e libera `checksum` para a nova. Se a linha antiga voltar, a chave antiga entra
  como o mesmo id, com as liberações da nova. A linha pode voltar pela cópia `.bak` que o próprio ryx guarda, ou nunca ter
  saído (B2). O hash do plano inclui a chave, mas a chave do registro, não a da conexão.
- **Reprodução:** sshd real, `pair` com chave nova, `grant`, e o `authorized_keys` anterior restaurado. O `submit` com a chave
  antiga deu `ok: true` com o SHA-256 do arquivo. Sem restaurar a linha, a chave antiga é negada.
- **Correção sugerida:** pôr a impressão digital no comando forçado (`--key SHA256:…`) e recusar se não for a do registro.

### B2. Revogação pela metade, sem segunda chance

- **Onde:** `src/ryx/network/mesh.py:505` (grava os pares antes), `:463` (leitura em UTF-8) e `:546` ("par já revogado").
- **Cenário:** se o `authorized_keys` tiver um comentário em latin-1 ou marcadores quebrados, o par vira `REVOKED` e o comando
  falha em seguida. Consertar o arquivo e repetir não adianta: a segunda tentativa só diz "par já revogado", e a linha
  fica. O RPC recusa o par, então o acesso está cortado; falta a segunda barreira. No `pair` é o inverso: o comando
  falha, mas o par fica `AUTHORIZED` e ganha a linha na próxima gravação.
- **Reprodução:** acrescentar `ssh-rsa AAAA jo\xe3o` em latin-1 e chamar `revoke` duas vezes: `UnicodeDecodeError` e depois
  "par já revogado", com a linha ainda no arquivo.
- **Correção sugerida:** `revoke` repetido deve refazer a sincronização. No `pair`, ler e montar o arquivo novo antes de
  gravar os pares. Ler e gravar o `authorized_keys` em bytes ou com `surrogateescape`.

### B3. Exceção não tratada e caminhos enviados ao par

- **Onde:** `src/ryx/network/mesh.py:582`, `:235` e `:645`; `src/ryx/cli.py`, no tratamento de erro do `_main`.
- **Cenário:** `handle_rpc` promete nunca levantar exceção e não mandar caminhos. Três casos quebram isso:
  1. `ts` igual a `10**400` causa `OverflowError`, e o par recebe o traceback com os caminhos do código pelo stderr;
  2. com a trava ocupada, a resposta traz o caminho completo do `mesh.lock`, que costuma ter o nome do usuário. Outras
     mensagens de `MeshError` com caminho saem pelo mesmo ponto;
  3. com `config.toml` inválido, o stderr leva o caminho e o nome da seção errada.

  O nó não cai: cada RPC é um processo próprio.
- **Reprodução:** `ryx node rpc --peer ID` com cada mensagem; o caso 1 também por sshd real.
- **Correção sugerida:** limitar `ts` a uma faixa de inteiros antes da conta. No `rpc`, trocar qualquer exceção por uma
  resposta genérica, com o detalhe só num registro local, e não escrever nada no stderr da conexão.

### B4. Tarefa de par revogado continua na fila

- **Onde:** `src/ryx/work/taskqueue.py:441` e `:513` (erro transitório volta para `QUEUED`), `:450` (`run_pending` não olha a origem).
- **Cenário:** um nome de arquivo com 300 letras dá erro de leitura e deixa a tarefa `QUEUED`. Duas assim ocupam o limite do
  perfil `personal`, e o próprio dono não consegue mais usar `ryx scheduler run` neste nó. Revogar o par não tira as
  tarefas, e `ryx tasks run --apply` ainda as executa.
- **Reprodução:** dois `submit` com `"a" * 300`, depois `revoke`. O agendador local respondeu "2 tarefas abertas, máximo 2", e
  `run_pending` rodou as duas. O efeito é limitado, porque só há tarefa de leitura, e `tasks run` limpa a fila.
- **Correção sugerida:** cancelar as tarefas abertas do par em `revoke` e `deny`, conferir a permissão antes de rodar tarefa
  com `origin`, e tratar nome longo demais como falha final.

### B5. Revogar durante um pedido não impede que ele rode

- **Onde:** `src/ryx/network/mesh.py:628`: o par é lido uma vez e usado até o fim.
- **Cenário:** a revogação que termina entre essa leitura e a execução não vale para o pedido em curso. A janela é curta: a
  espera da trava (até 1 s) mais a medição do aparelho.
- **Reprodução:** `revoke` chamado dentro da medição. O par ficou `REVOKED`, e a resposta foi `SUCCEEDED`.
- **Correção sugerida:** reler o par e a liberação logo antes de `run_one`. É obrigatório antes da primeira tarefa com efeito.

### B6. A checagem do sshd erra para o lado perigoso

- **Onde:** `src/ryx/modules/server.py:82` e `:170`.
- **Cenário:** só no caminho de reserva, quando `sshd -T` não responde, o valor não perde comentário nem aspas. Em qualquer
  caminho, `KbdInteractiveAuthentication` é ignorado; com PAM, ele permite senha.
- **Reprodução:** comparado com `sshd -T` do OpenSSH 9.6:

  | Linha | sshd | ryx, pelos arquivos | ryx, com `sshd -T` |
  |---|---|---|---|
  | `PasswordAuthentication yes # casa` | ligada | **desligada** | ligada |
  | `PasswordAuthentication "yes"` | ligada | **desligada** | ligada |
  | `no`, com `KbdInteractiveAuthentication yes` e `UsePAM yes` | teclado interativo ligado | **desligada** | **desligada** |

  Na última linha foi conferida a config efetiva; não houve login por senha com PAM.
- **Correção sugerida:** dizer "desligado" só se o valor for exatamente `no`, tirar aspas e comentário, e avisar quando
  `kbdinteractiveauthentication` e `usepam` estiverem ligados.

### B7. Chave revogada volta com outro id, sem aviso

- **Onde:** `src/ryx/network/mesh.py:383`: a comparação só olha pares `AUTHORIZED`.
- **Cenário:** quem escolhe o `node_id` é o próprio par. Um par revogado muda o seu e pede para parear de novo. O dono ainda
  precisa conferir a impressão digital, mas o ryx não diz que aquela chave foi revogada.
- **Reprodução:** depois de `revoke`, `plan_pair` com id `ffffffffffffffff` e a mesma chave passa, com `replaces=None`.
- **Correção sugerida:** avisar e exigir uma confirmação própria quando a chave for de um par revogado.

### B8. `$` aceita uma quebra de linha no fim

- **Onde:** `src/ryx/network/mesh.py:65-70` e `KEY_RE` em `mesh_tasks.py`, usadas com `.match`.
- **Cenário:** `make_endpoint("h\n", …)` e `plan_pair` com id terminado em `\n` passam. O id quebra a linha do
  `authorized_keys` em duas.
- **Reprodução:** com sshd real, o acesso foi negado (`Permission denied`). Falha fechada: não achei como injetar conteúdo,
  porque só uma quebra passa e só no fim.
- **Correção sugerida:** trocar `.match` por `.fullmatch`.

### B9. Link em círculo na pasta de config

- **Onde:** `permissions.inside`, chamado por `_execute_checksum` em `src/ryx/work/taskqueue.py`.
- **Cenário:** no Python 3.11 e 3.12, `resolve()` levanta `RuntimeError`, que `run_one` não trata. Pela leitura, a tarefa fica
  `RUNNING` até o prazo vencer. Só o dono cria esse link, e o par não consegue.
- **Reprodução:** `loop -> loop` e `_execute_checksum(root, {"path": "loop"})` nas duas versões. No 3.13 o erro é tratado.
- **Correção sugerida:** `inside` devolver `False` também para `RuntimeError` e `OSError`.

## 5. Plausível, não reproduzido

- **Trocar o arquivo entre a conferência e a abertura** (`_execute_checksum`): quem já escreve na pasta de config poderia pôr
  um link ou FIFO nesse intervalo. É o mesmo usuário do ryx, então não cruza fronteira; não montei a corrida. Abrir com
  `O_NOFOLLOW | O_NONBLOCK` e conferir com `fstat` resolveria.
- **Gasto de bateria por `capabilities`:** não exige liberação nem tem limite de frequência, e cada chamada abre `git`, `ssh`,
  `curl` e, no Termux, a leitura da bateria. Medir isso só faz sentido no aparelho.
- **Par que anuncia medidas ótimas:** com `--share`, um par que diga ser `dedicated` tende a ser escolhido, recebe o conteúdo e
  pode mentir no resultado. Decorre do desenho da ADR-0008. Vale escrever isso no modelo de ameaças e, talvez, permitir
  escolher para quais pares o `--share` vale.

## 6. O que resistiu (DESCARTADO)

| Tentativa | Resultado |
|---|---|
| Host ou usuário com `-` no início, espaço, `%`, `*`, `!`, vírgula ou quebra de linha no meio | recusado; o `--` antes do host também protege |
| `RYX_HOME` ou `PYTHONPATH` com aspas, espaço, `$()` ou vírgula no comando forçado | recusado |
| Pedir um comando livre pelo `ssh` (`id`) | ignorado; só o RPC responde |
| Chave de host diferente da pareada | conexão recusada, salvo A3 |
| Par revogado com sessão já aberta | recusado: os pares são lidos depois da mensagem |
| Id desconhecido em `--peer` | recusado |
| Repetir a mensagem em toda a janela, com `ts` 120 s à frente | recusado como repetição e depois por tempo, sem folga entre os dois |
| Esgotar nonces | com 50 mil guardados, 0,07 s por mensagem e 2,5 MB; eles vencem em 240 s |
| Impedir a revogação mantendo a trava ocupada (8 processos) | revogou em 0,06 s |
| `checksum` com link para fora, `/dev/zero`, FIFO, pasta com link, `..`, caminho absoluto, NUL, 17 MiB | recusado |
| JSON com NaN, surrogate solto, chave repetida, 30 mil níveis, `args` profundo | recusado ou sem efeito; na chave repetida vale a última, e só há um interpretador |
| Resposta com `id` ou `v` diferentes | recusada |
| Trocar a versão do protocolo | só a 1 é aceita; `1.0` passa como 1, sem efeito |
| Modos dos arquivos | `mesh/` 0700; chave, pares, `known_hosts`, cópias e `authorized_keys` 0600 |

A liberação por hash do plano foi conferida só por leitura: muda com o tipo, o par, a chave e a versão, e some ao parear de
novo ou revogar. Ela protege contra registro desatualizado, não contra quem já edita o `peers.json`.

## 7. O que não foi olhado

- Aparelho real, sshd do Termux, Android, macOS e Windows (lá a trava de `locks.py` é outra).
- Login por senha com PAM e o próprio OpenSSH.
- Busca automática de entradas (fuzzing) e cobertura de mutação do mesh.
- `providers.py` e `boot.py`: só leitura rápida, sem reprodução. Nada a relatar, e isso não vale como revisão.
- Instalador, backup e os outros módulos.

## 8. Ordem sugerida

1. A4, trocando a trava por `flock`, e B2: juntos fecham os casos em que a revogação não se sustenta.
2. A1 e A2: poucas linhas e exploráveis por qualquer par que tenha a permissão indicada.
3. A3, A5 e B1: identidade do par e da chave.
4. A6 antes do primeiro uso em celular.
5. B5 e B4 antes da primeira tarefa com efeito.

## 9. Segunda passada (26/12/2026)

Quem achou os problemas conferiu as correções no commit `63b541b`, com sshd real em loopback. A1 a A6, B1 a B4 e B7 a B9
não se repetiram. O resto:

| # | Resultado | O que ficou |
|---|---|---|
| B5 | **PARCIAL, aceito** | tarefa já reivindicada quando a revogação chega termina de rodar. Em 25 pedidos disputando com a revogação, 22 rodaram e 3 foram cancelados. Só tarefa de leitura é aceita de outro nó |
| B6 | corrigido depois | bloco `Match` que religa a senha passava como "desligado"; agora avisa. Conferido com o `sshd -T` |
| N1 (novo) | corrigido | mensagem de 60 KB feita para isso gastava 2 a 3 s de CPU na máscara do log; o texto é cortado antes |
| N2 (novo) | corrigido | pedido sem versão do HTTP dava 500 no painel; agora dá 400 |
