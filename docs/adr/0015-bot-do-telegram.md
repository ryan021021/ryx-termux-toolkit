# ADR-0015 — Bot do Telegram, só para o dono

Estado: ACEITA (29/12/2026), a pedido do mantenedor, para o Linux. Telegram real e aparelho: NOT RUN.
Usa os serviços da 0014 e não muda o que ela decidiu.

## Contexto

O celular é o lugar fixo dos programas do mantenedor, sem computador nem VPS paga. Faltava ver e mandar nele de longe. SSH e
painel exigem estar na mesma rede; um bot só faz pedido de saída, então funciona sem abrir porta.

## Decisão

1. **Desligado até a pessoa configurar.** `ryx bot setup` pede o token no próprio aparelho, sem mostrar, e exige `--apply --yes`.
2. **Um dono.** O `setup` sorteia um código e aceita como dono quem o mandar em conversa particular. O resto é ignorado, sem resposta.
3. **Lista fechada:** estado, serviços, registro, tarefas; ligar, parar e religar serviço já cadastrado. Texto livre não vira
   comando; vai para um modelo de IA só se a pessoa ligar ([0018](0018-agentes-grok-e-ia-no-bot.md)). Cadastrar programa continua só na CLI.
4. **Mudança pede confirmação** por botão, que vale uma vez, por 2 minutos, com o hash do plano do painel. Leitura não pede.
5. **O bot não para a si mesmo:** pelo Telegram não haveria como voltar.
6. **O token fica em `state/bot.json`, 0600,** fora do que o backup copia. Ele faz parte do endereço da API, então erro nenhum mostra
   o endereço, redirecionamento é recusado e o log mascara o formato.
7. **Consulta longa (`getUpdates`)**: o pedido fica aberto até 50 s. Sem rede, a espera cresce até 5 minutos.
8. **Quem mantém no ar é o runit,** como em qualquer serviço (`ryx bot serve`).
9. **Avisa sozinho** quando um serviço cai, para ou volta. Olha a cada minuto e manda no máximo um aviso de queda por hora para cada
   serviço. O que o dono mandou pelo bot não vira aviso; o que ele parou pelo painel ou pelo Termux, sim.

## Riscos e limites

- As respostas passam pelos servidores do Telegram e ficam no histórico da conversa. A conversa com bot não é cifrada de ponta a ponta.
- Quem tomar a conta do dono no Telegram manda nos serviços já cadastrados, inclusive parar o sshd.
- O contrato da API foi conferido pela documentação embutida no pacote `aiogram` 3.34.0, porque o site do Telegram não abre no
  ambiente de desenvolvimento.
- O aviso de queda depende do próprio bot: se o Android fechar o Termux inteiro, ou faltar internet, nada chega.
