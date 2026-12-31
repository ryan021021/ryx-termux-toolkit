# ADR-0018: Agentes que rodam sozinhos, Grok e a IA do bot

Estado: ACEITA (30/12/2026), a pedido do mantenedor. Completa a [0009](0009-adaptadores-de-ia.md) e muda o item 3 da
[0015](0015-bot-do-telegram.md): texto livre agora pode ir a um modelo, se a pessoa ligar. Ele continua sem virar comando.

## Decisão

1. **Texto entra, texto sai.** Agente e IA do bot não têm ferramenta, não leem arquivo e não apertam botão. Resposta com `/parar sshd`
   é só um texto na tela.
2. **A marca fica no próprio agente.** Modelo que sai do aparelho (`colab`, `claude`, `grok`) ou que pesa nele (`llama`) exige
   `--allow sim` ao criar, e a simulação diz o que sai.
3. **Gasto tem teto.** Agente: de 15 min a uma semana, no máximo 96 rodadas por dia, um por vez, até 20 agentes. Bot: 100 perguntas por
   dia. Grok: 50 por dia, somando tudo. A rodada é contada **antes** da pergunta, então queda no meio não vira repetição.
4. **Quem mantém no ar é o runit** (`ryx agents serve`, `ryx bot serve`). Atrasado roda uma vez, não uma por hora perdida.
5. **`grok` usa a API da xAI com a chave da pessoa.** Digitada sem aparecer, em `state/grok.json`, 0600, fora do backup. O pedido vai com
   `store: false`. Conferir o estado lista os modelos e não gera nada. Sem chave, fica `CONFIGURATION_REQUIRED`.
6. **As medidas do aparelho** (bateria, memória, disco, nomes de serviços) só vão junto quando o agente é criado para isso.

## Riscos e limites

- O modelo pode errar ou inventar. Agente avisa, não conserta.
- Grok: testado com servidor falso; com a API real, NOT VERIFIED. O custo mostrado é o que a xAI informa.
- O teto diário do bot fica na memória: religar o bot zera a conta. O do Grok e o dos agentes ficam no disco.
- Se o Android fechar o Termux, os agentes param até ele voltar.
- O Grok Build, a CLI da xAI, pede glibc e não roda direto no Termux.
