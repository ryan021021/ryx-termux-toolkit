# ADR-0023: Vários bots de IA, com convidados

Estado: ACEITA (31/12/2026). Completa a [0015](0015-bot-do-telegram.md), que continua valendo para o bot de controle.

## Decisão

1. **Dois tipos, separados.** O de controle manda no servidor e só atende o dono. O de IA só conversa: não vê o aparelho, não liga serviço
   e não lê arquivo além do que o dono escolheu como fonte.
2. **Cada bot de IA tem token, jeito, IA, reserva e teto próprios.** Até 10 por aparelho, num processo só (`ryx bot run`).
3. **Convidado entra por convite**, que vale um dia e uma pessoa. Só a soma do código fica gravada. Quem não foi convidado não recebe
   resposta nenhuma, nem erro.
4. **Dois tetos por dia**, o do bot e o de cada convidado, contados antes de perguntar e gravados em disco.
5. **Conversa separada por pessoa**, só na memória. O motivo de uma falha só aparece para o dono.
6. **Ligar pelo painel:** a pessoa cola o token, o ryx confere com o Telegram e espera ela tocar em Iniciar. O token vai no corpo do pedido e
   não volta em resposta nenhuma.

## Limites

- O texto do convidado chega ao serviço da conta escolhida. A tela avisa isso a quem liga o bot.
- Provado com Telegram falso. Com o real, NOT VERIFIED.
