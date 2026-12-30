# ADR-0016 — Frota: vários celulares no lugar de uma VPS

Estado: PROPOSTA (30/12/2026), a pedido do mantenedor. Nada desta página está implementado, salvo o que a tabela "O que já
existe" aponta. Estende a 0004, a 0008 e a 0014.

## Contexto

O mantenedor quer juntar 5 celulares de 256 GB no mesh e usá-los como uma VPS só, para bots e agentes de IA, sem mensalidade.

## O que "virar um só" significa aqui

| Recurso | Junta? | Como fica |
|---|---|---|
| Endereço, painel e fila | sim | manda-se em um lugar, e o agendador escolhe o aparelho |
| Armazenamento | em parte | soma, menos as cópias; cada arquivo inteiro fica em um ou mais aparelhos |
| Processador | por tarefa | 5 tarefas rodam em 5 aparelhos; uma tarefa só não fica 5 vezes mais rápida |
| Memória | não | um programa precisa caber na memória de um aparelho |

Conta do armazenamento, estimada com 225 GB úteis por aparelho de 256 GB e 15% de folga:

| Cópias de cada arquivo | Espaço útil em 5 aparelhos | Aguenta perder |
|---|---|---|
| 1 | cerca de 950 GB | nenhum |
| **2 (padrão proposto)** | **cerca de 480 GB** | 1 aparelho |
| 3 | cerca de 320 GB | 2 aparelhos |

Serve bem: bots, agentes que chamam uma API de IA, automações, sites pequenos, filas, cópias de segurança. Não serve: programa
que precise de mais memória que um aparelho, modelo de IA grande rodando local, serviço que não possa cair.

## O que já existe

| Peça | Onde | Falta |
|---|---|---|
| Nós com chave própria, pareamento e revogação | `ryx node` (0004) | provar entre dois aparelhos reais |
| Fila e escolha do aparelho por bateria, calor e memória | `ryx tasks`, `ryx scheduler` (0008) | tipos de tarefa úteis para bots |
| Serviço que religa sozinho | `ryx server` (0014) | mandar em serviço de outro nó |
| Controle de longe sem abrir porta | `ryx bot` (0015) | enxergar mais de um aparelho |

## Decisão proposta

1. **Uma versão só, antes de tudo.** Há duas linhas do ryx desde 22/10/2026: o `main` e a do computador do mantenedor, que é a
   que roda no A15. Cada uma tem o seu mesh. O `main` é a base; o que só a outra tem entra em partes, com teste. Nenhum segundo
   aparelho entra antes disso.
2. **Serviço tem dono único.** Bot não pode rodar em dois aparelhos ao mesmo tempo: responderia em dobro. Cada serviço da frota
   fica em um nó, e os outros sabem qual.
3. **Troca automática só com maioria.** Um serviço muda de aparelho quando mais da metade dos nós concorda que o dono sumiu, e o
   dono que perde a maioria para o serviço sozinho. Com 5 nós, aguenta perder 2. Com 2 nós não há maioria: a troca é à mão.
4. **O nó decide o que aceita.** O mesh continua sem shell livre. Um nó só liga, a pedido de outro, serviço que o dono já cadastrou
   nele e liberou com `ryx node grant`.
5. **Arquivo e banco são coisas diferentes.** Pasta de arquivos tem 2 cópias, por um sincronizador já pronto (o Syncthing já está no
   A15). Banco de dados aberto não é sincronizado, porque corrompe: tem um dono e cópia de segurança periódica nos outros.
6. **Segredo fica onde é usado.** Token de bot e chave de API não vão para a pasta sincronizada.
7. **Nada exposto à internet.** De fora, entra-se pelo bot ou por uma VPN do mantenedor.

## Etapas

Cada uma só abre quando a anterior cumpre a saída.

| Etapa | Entrega | Saída |
|---|---|---|
| 1. Um nó firme | versão unificada no A15 | `testar-no-aparelho.sh` com PASS nas duas partes; serviços de hoje de pé |
| 2. Dois nós | pareamento real | `testar-mesh-em-casa.py` com PASS entre dois celulares |
| 3. Visão da frota | um comando e uma tela com todos os nós, só leitura | mostra nó fora do ar como fora do ar, sem inventar medida |
| 4. Serviço em outro nó | ligar, parar e mover à mão | mover um bot entre dois nós sem resposta em dobro |
| 5. Armazenamento | pastas com 2 cópias e conferência | apagar um nó e recuperar tudo do outro |
| 6. Troca automática | maioria e dono único | com 3 nós ou mais, desligar o dono e o bot voltar em outro |
| 7. Agentes de IA | agentes como serviços, com limite de gasto por dia | um agente roda 7 dias, com o gasto registrado |

## Riscos e limites

- **Não é uma VPS de datacenter.** O Android pode encerrar o Termux. A frota diminui o tempo fora do ar; não o zera.
- **A casa é um ponto único de falha:** sem luz ou internet, os 5 caem juntos. Uma cópia fora de casa continua necessária.
- **Bateria sempre na tomada estufa.** Limite de carga ligado, aparelho ventilado, fora da cama e de gaveta, e inspeção mensal.
- **Custo:** some a mensalidade; ficam aparelhos, energia e o uso das APIs de IA.
- Aparelho com pouca memória recebe pouco. No A15 (3,5 GB), com os serviços atuais, sobrava cerca de 1 GB em 30/12/2026.

## O que confirma ou derruba esta proposta

A etapa 2. Se dois aparelhos reais não trocarem tarefa de forma estável por alguns dias, o transporte da 0004 é revisto antes de
comprar os outros três.
