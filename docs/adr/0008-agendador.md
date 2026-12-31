# ADR-0008: Agendador, com eliminação antes da escolha

Estado: ACEITA para o Linux (25/12/2026). O mantenedor autorizou nesse dia abrir a fase 3 antes de a fase 2 ser
testada em dois aparelhos reais. É uma exceção à regra da v2.1 §18 ("cada fase só abre quando a anterior cumpre a
saída"): a fase 2 **continua não concluída**, e nada aqui conta como prova em aparelho.

## Contexto

A v2.1 §18 pede, na fase 3, elegibilidade por recurso, permissão e privacidade, bateria e temperatura quando
mensuráveis, prioridade, retry limitado, lease e explicação da escolha, com medida desconhecida tratada como
desconhecida. A ADR-0003 já dizia que o agendador só decide por medida fresca.

## Decisão

1. **Primeiro elimina, depois ordena** (`src/ryx/work/scheduler.py`, só regras, sem rede nem disco). Um nó sai por falta de
   permissão, rede, capacidade, perfil, memória, disco, bateria, temperatura ou fila cheia, sempre com o motivo.
2. **Quem recebe confere de novo, com as próprias medidas.** O que o par anuncia serve para escolher; o que protege o
   aparelho é a conferência em quem executa, porque o anúncio pode estar velho ou errado.
3. **Medida ausente é `None`.** Tarefa leve passa e a explicação lista o que não foi medido; tarefa pesada é recusada.
   Tipo de tarefa que não declara o peso é pesado. Sem saber se o nó é móvel, ele conta como móvel.
4. **As medidas são pedidas na hora da escolha** e não ficam guardadas, então não existe medida velha para usar.
5. **O conteúdo só sai do nó com `--share`.** Sem ele, nenhum par é consultado.
6. **Só tarefa portátil é agendada:** a entrada viaja no pedido (`validate-config`). `checksum` depende do arquivo de
   cada aparelho e continua com destino escolhido à mão (`ryx node submit`).
7. **Troca de nó limitada:** até 3 nós por tarefa e 20 envios por pedido. O nó que não respondeu pode ter rodado; por
   isso só tarefa de leitura é agendada.

Ordem de preferência entre os que servem: perfil (`dedicated`, `worker`, `personal`), na tomada ou sem bateria, este nó
antes da rede, menos medidas desconhecidas, menos tarefas abertas, mais memória livre e, no empate, o `node_id`.

| Perfil | Tarefa pesada | Bateria mínima fora da tomada | Temperatura máxima | Memória reservada | Tarefas abertas |
|---|---|---|---|---|---|
| `personal` (padrão) | não | 50% | 38 °C | 256 MB | 2 |
| `worker` | sim | 30% | 42 °C | 128 MB | 5 |
| `dedicated` | sim | 20% | 45 °C | 64 MB | 10 |

## Consequências e limites

- Os números da tabela são iniciais e conservadores; **nenhum foi calibrado em aparelho real**.
- Bateria e temperatura vêm do termux-api. No Linux, a bateria vem de `/sys/class/power_supply` e a temperatura não é
  medida. No macOS e no Windows, memória e bateria ficam desconhecidas.
- Um par autorizado passa a ver perfil, memória e disco livres, bateria, temperatura e número de tarefas deste nó.
- O limite de tarefas abertas do perfil é conferido antes de entrar na fila, sem trava entre as duas coisas: pedidos
  simultâneos podem passar um pouco dele. O limite de 10 por par é conferido com a trava.
- Fora desta versão: custo de transferência, prazo por tarefa, tipo de rede, reuso de modelo, orçamento e histórico de
  confiabilidade. Não existe ainda nenhum tipo de tarefa pesado; a recusa é provada com um tipo de teste.
- Não há processo em segundo plano: o agendador roda quando você chama `ryx scheduler`.
