# ADR-0020: Contas de IA, várias e com login direto

Estado: ACEITA (31/12/2026), a pedido do mantenedor. Completa a [0009](0009-adaptadores-de-ia.md): a troca automática de provedor continua
proibida; a reserva só existe se a pessoa escolher uma.

## Decisão

1. **Uma conta é um nome.** `conta:NOME` vale em todo lugar que escolhe quem responde: agente, bot, conversa e terminal. Dá para ter várias
   do mesmo serviço.
2. **Login direto só onde o serviço oferece para programa de terceiro**, por OAuth com PKCE: OpenRouter, Kilo e Pollinations. A pessoa
   entra no site deles, e o ryx recebe uma chave que ela pode revogar lá. O segredo da troca não sai da memória, o `state` vale uma vez e
   o login vence em 10 minutos. O ryx pede só o direito de conversar com modelo; perfil e e-mail, não.
3. **Claude Code, Codex, Grok, Copilot, Antigravity e OpenCode entram pelo próprio programa.** O ryx abre o comando oficial e mais nada:
   não vê, não copia, não repassa e não usa a credencial. Codex, Grok e Copilot mostram a página do login: o painel simula, abre o login
   sem outra pergunta e põe o endereço e o código em botões. É a única ação que grava sem o segundo toque, porque não troca nem apaga nada.
   No app, o Codex usa o login normal, que volta para o próprio celular; o por código exige ligar uma opção na segurança do ChatGPT e fica
   para navegador em outro aparelho.
   A Anthropic não deixa terceiro oferecer nem intermediar login do Claude.ai, e o
   Google não deixa usar o OAuth do Gemini CLI. No app, um toque abre o programa no terminal do Termux (ADR-0029).
4. **O resto entra com chave**, digitada sem aparecer ou colada no painel. Um formato só (`/v1/chat/completions`) atende Groq, Gemini,
   OpenAI, Anthropic, DeepSeek, Mistral, Cerebras, Hugging Face, NVIDIA e também Ollama e LM Studio neste aparelho.
5. **Ligar prova a conta** pela lista de modelos, que não gera nada. Com modelo grátis na lista, ele é o escolhido; sem nenhum, a pessoa
   escolhe. Conta que não responde não é gravada.
6. **Teto por dia em cada conta**, contado antes da pergunta e gravado em disco.
7. **Endereço só `https://`**, ou `http://` se for este aparelho: chave não anda em claro na rede.

## Onde a chave fica

`state/contas.json`, só para o usuário (0600), fora do backup. Nunca em argumento, registro, resposta do painel ou mensagem de erro. A volta
do login chega por `localhost`, o único nome que o provedor aceita, num caminho que só faz isso, não lê cookie e não dá sessão.

## Chave que vence

A chave do Kilo vale 10 minutos e vem com outra, de uso único, que a renova. Usar a segunda duas vezes encerra o login inteiro, então:

- renova um processo por vez, sob trava, e os outros aproveitam o resultado;
- a chave nova e a renovação seguinte são gravadas juntas, antes de usar;
- sem internet ou com pedido de espera, nada foi trocado e dá para tentar depois. Resposta perdida ou recusa nunca é repetida: a pessoa
  entra de novo;
- a Pollinations não renova: a chave vale o prazo que a pessoa marcou lá, 30 dias por padrão.

## Quem ficou de fora, em 31/12/2026

- **Hugging Face**: aceita, mas o programa precisa ser registrado numa conta. Falta esse registro; por enquanto, o token.
- **Chutes**: exige segredo do programa, que num app aberto não é segredo.
- **Vercel AI Gateway e Poe**: não achei login para terceiros na documentação. **GitHub Models** foi encerrado em 30/07/2026.

## Limites

- Testado com servidor falso. Com os serviços de verdade, provado até a tela de autorizar e a recusa de um código falso. O fim, com conta
  real, NOT VERIFIED.
- Modelo grátis do Kilo pode treinar com o que a pessoa escreve. A tela de entrada diz isso.
- No Windows a proteção do arquivo é a da pasta do usuário, não 0600.
- Preço e modelo grátis são o que o serviço informa na hora.
