# ADR-0022: O que um agente pode ler, e quando ele acorda

Estado: ACEITA (31/12/2026). Muda o item 1 da [0018](0018-agentes-grok-e-ia-no-bot.md): agente agora lê, mas só o que a pessoa escolheu.

## Decisão

1. **A pessoa escolhe as fontes ao criar, e o ryx lê antes de perguntar.** O modelo nunca pede para abrir nada. Ele continua sem ferramenta.
2. **Fontes:** medidas do aparelho, as próprias respostas, uma página, um arquivo da pasta dos agentes, o registro de um serviço e a última
   resposta de outro agente. No máximo 6.
3. **Página só pública e só `https://`.** O endereço é resolvido uma vez, todos os IPs precisam ser públicos e a conexão vai para o IP
   conferido. Isso impede que uma página leve o agente para dentro da rede de casa. Tamanho, tempo e redirecionamentos têm teto.
4. **Texto de fora é dado.** Vai num bloco marcado, e a regra manda o modelo ignorar pedido que venha de lá. Isso reduz, não elimina, a
   chance de um texto malicioso torcer a resposta. Como a resposta é só texto, o estrago possível é uma mensagem errada.
5. **Acorda por intervalo, por horário do relógio do aparelho ou por acontecimento** (bateria, calor, disco, memória, serviço caído). Medida
   que falta não dispara.
6. **Fonte que falha aparece como falha**, para o modelo não inventar o conteúdo.
7. **Resposta em arquivo**, se a pessoa quiser: um por dia, 60 dias.

## Limites

- Página que só monta o conteúdo com JavaScript aparece vazia.
- O arquivo dos agentes é a versão 2; a 1 é lida e atualizada. Um ryx mais antigo não lê a 2.
