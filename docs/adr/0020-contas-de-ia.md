# ADR-0020: Contas de IA, várias e com login direto

Estado: ACEITA (31/12/2026), a pedido do mantenedor. Completa a [0009](0009-adaptadores-de-ia.md): a troca automática de provedor continua
proibida; a reserva só existe se a pessoa escolher uma.

## Decisão

1. **Uma conta é um nome.** `conta:NOME` vale em todo lugar que escolhe quem responde: agente, bot, conversa e terminal. Dá para ter várias
   do mesmo serviço.
2. **Login direto só onde o serviço oferece para programa de terceiro.** Hoje é o OpenRouter, por OAuth com PKCE: a pessoa entra no site
   deles, e o ryx recebe uma chave que ela pode revogar lá. O segredo da troca não sai da memória, o `state` vale uma vez e o login vence
   em 10 minutos.
3. **Claude Code, Codex e Grok entram pelo próprio programa.** O ryx abre o comando oficial e mais nada: não vê, não copia e não usa a
   credencial. A Anthropic não deixa terceiro oferecer login do Claude.ai, e o Google não deixa usar o OAuth do Gemini CLI. Para o Gemini,
   a chave da API.
4. **O resto entra com chave**, digitada sem aparecer ou colada no painel. Um formato só (`/v1/chat/completions`) atende Groq, Gemini,
   OpenAI, Anthropic, DeepSeek, Mistral, Cerebras, Hugging Face, NVIDIA e também Ollama e LM Studio neste aparelho.
5. **Ligar prova a conta** pela lista de modelos, que não gera nada. Com modelo grátis na lista, ele é o escolhido; sem nenhum, a pessoa
   escolhe. Conta que não responde não é gravada.
6. **Teto por dia em cada conta**, contado antes da pergunta e gravado em disco.
7. **Endereço só `https://`**, ou `http://` se for este aparelho: chave não anda em claro na rede.

## Onde a chave fica

`state/contas.json`, só para o usuário (0600), fora do backup. Nunca em argumento, registro, resposta do painel ou mensagem de erro. A volta
do login chega por `localhost`, o único nome que o provedor aceita, num caminho que só faz isso, não lê cookie e não dá sessão.

## Limites

- Testado com servidor falso. Com conta real, NOT VERIFIED.
- No Windows a proteção do arquivo é a da pasta do usuário, não 0600.
- Preço e modelo grátis são o que o serviço informa na hora.
