# ADR-0004 — Transporte e identidade do mesh pelo OpenSSH

Estado: ACEITA pelo mantenedor em 14/12/2026, para o mesh v1 no Linux (dois nós na mesma máquina). A revisão
de segurança independente continua pendente, e nada de mesh roda em aparelho real antes dela e do
[modelo de ameaças](../security/THREAT_MODEL.md) estar aceito.

## Contexto

A diretiva proíbe criptografia caseira e pede identidade gerada no aparelho, pareamento confirmado pelo
usuário, impressão digital, revogação e transporte autenticado. A biblioteca padrão do Python faz TLS, mas
**não gera** chave nem certificado; o A15 não tem `openssl` no PATH (F6). O OpenSSH já está no Termux, roda
sem root e é um protocolo revisado.

## Opções

| Opção | Prós | Contras |
|---|---|---|
| A. OpenSSH (`ssh-keygen` ed25519, `authorized_keys` com `command=` e `restrict`) | já instalado; impressão digital padrão; revogação = tirar a linha | um processo `ssh` por chamada; precisa de sshd em cada nó que recebe tarefa |
| B. TLS mútuo com `ssl` + `openssl` para gerar certificados | conexão persistente | depende de binário ausente; gestão de CA própria |
| C. TLS mútuo com o pacote `cryptography` | API completa | dependência nativa pesada no Termux; contraria ADR-0001 no núcleo |

## Decisão

Opção A para o mesh v1: identidade = par ed25519 do ryx (separado da chave pessoal do usuário); pareamento =
mostrar e confirmar a impressão digital nos dois aparelhos; autorização = linha em `authorized_keys` com
`restrict,command="ryx node rpc"`, que aceita só mensagens tipadas e valida tudo pela política (ADR-0002).

## Consequências

- Nenhum shell livre pelo mesh: o `command=` forçado ignora o comando pedido pelo par.
- O sshd do nó passa a ser parte da superfície de ataque do ryx; escuta, senha e chaves precisam de checagem
  no `doctor` (relaciona-se ao achado F7).
- Reavaliar B ou C se a latência por chamada inviabilizar o agendador.

## Implementação (mesh v1)

`src/ryx/network/` (`identity`, `pairing`, `access`, `wire`, `ssh`, `mesh_tasks`) e o módulo `node`. O que a v1 faz e
não faz:

- RPC com `ping`, `status`, `capabilities` e `submit`. `submit` passa pela ADR-0002: o dono do nó libera um
  tipo de tarefa para um par (`ryx node grant`), a liberação guarda o hash do plano e `decide_plan` a confere a
  cada pedido. Só tarefa de leitura; a primeira com efeito exige antes o controle M6 completo.
- A entrega é pelo menos uma vez, com chave de repetição. Não há processo em segundo plano: o heartbeat é o
  `ryx node check` e o reenvio é o `ryx node sync`, chamados pelo usuário.
- O comando forçado grava caminhos absolutos do Python e, se definidos, de `RYX_HOME` e `PYTHONPATH`;
  mudou de lugar, pareie de novo.
- A checagem do sshd (senha, escuta e chaves; M8, achado F7) existe em `ryx server status` (T106) e, com par
  autorizado, em `ryx doctor`. Só avisa: o pareamento não é bloqueado por um sshd mal configurado. Falta rodá-la no
  aparelho (A15-9).
