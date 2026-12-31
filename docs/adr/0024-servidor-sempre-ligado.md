# ADR-0024: Servidor sempre ligado, com uma guarda

Estado: ACEITA (31/12/2026), a pedido do mantenedor. Completa a [0014](0014-celular-como-servidor.md) e muda o ponto 5 dela.

## Decisão

1. **Um comando só, `ryx server always`.** Sem `--apply` ele confere peça por peça. Com `--apply --yes` liga o que falta: script de
   início, guarda, painel e, se existirem, agentes e bots.
2. **Vale no perfil `personal`.** Pedir este comando já é dizer que o aparelho é um servidor. `ryx server boot install` continua recusado ali.
3. **Script da pessoa é respeitado.** Se outro arquivo do Termux:Boot já liga os serviços, o ryx reconhece e não grava o dele.
4. **O Termux:Boot é conferido** pela lista de pacotes do Android. Sem resposta confiável, a tela diz que não sabe.
5. **A guarda é um serviço comum.** O supervisor já religa o que sai. Ela cuida do que ele não vê: programa que não responde na porta,
   queda repetida, aparelho que reiniciou, bateria, calor, disco e memória.
6. **Ela só religa o que está no ar e não responde**, depois de três silêncios, no máximo três vezes por hora. O que a pessoa parou fica parado.
7. **Avisos com freio:** intervalo por assunto e até 20 por hora. Tudo fica no diário, mesmo sem Telegram. Com a guarda viva, o bot não
   repete os avisos dele.
8. **Medidas a cada cinco minutos, por sete dias.** O tempo no ar sai dos buracos entre elas: é medida, não promessa.
9. **Foco em celular.** Um supervisor próprio para Linux e Windows foi rascunhado e descartado a pedido do mantenedor.

## Limites

- O Android ainda pode fechar o Termux inteiro. Aí nada roda, nem a guarda, até alguém abrir o Termux ou o aparelho reiniciar.
- Economia de bateria não dá para medir sem root: o ryx orienta por fabricante e diz que não mediu.
- A guarda sonda o painel e os apps da loja que têm porta conhecida. Os outros serviços contam só pelo processo.
- Reinício de um aparelho de verdade com este script: NOT VERIFIED.
