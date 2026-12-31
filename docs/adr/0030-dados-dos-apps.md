# ADR-0030: Dados dos apps: cópia, volta e um toque só

Estado: ACEITA (31/12/2026), a pedido do mantenedor. Completa a [0017](0017-loja-de-apps.md).

## Decisão

1. **Um toque instala e põe no ar** (`store install APP --serve`). A porta e o supervisor são conferidos antes de baixar.
2. **O peso é o de verdade:** a soma do apt, com as dependências. Sem 500 MB de sobra depois, não instala. Se faltar a ficha de um pacote,
   o ryx diz que não sabe, em vez de mostrar meia conta.
3. **Desinstalar tira do ar primeiro.** Serviço que a pessoa mudou não é tocado, e aí nada é desinstalado. Os dados ficam sempre.
4. **Cópia dos dados** em `backups/apps/APP`, com SHA-256 ao lado. O app para durante a cópia: banco copiado aberto pode não abrir depois.
   Se a cópia falhar, ele volta ao ar do mesmo jeito. Ficam as 5 mais novas.
5. **Voltar uma cópia** monta tudo ao lado, confere e só então troca. Os dados de agora viram uma cópia antes: dá para desfazer.
6. **O servidor diz quem pesa:** memória e processador de cada serviço, com tudo o que ele abriu, e o nome de quem mais usa no aviso de
   memória baixa.

## Riscos e limites

- A soma pega cópia estragada, não cópia trocada por quem já manda no Termux.
- Atalho e soquete ficam fora da cópia; o ryx diz quantos foram.
- As cópias ficam no mesmo celular. Aparelho perdido leva as duas coisas: para guardar fora, baixe pela página Arquivos ou use o SFTP.
- A memória somada conta mais de uma vez o que os processos dividem: serve para comparar, não para fechar a conta.
