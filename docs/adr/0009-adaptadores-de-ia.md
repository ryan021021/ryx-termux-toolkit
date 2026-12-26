# ADR-0009: Adaptadores de IA, com contrato único, local e sem troca automática

Estado: ACEITA para o Linux (26/12/2026). Três adaptadores implementados: `rules`, `llama` e `claude`.

## Contexto

A v2.1 §18 (fase 4) pede um adaptador por vez: executor determinístico, inferência local, uma integração de agente
verificada, e outros só com caso de uso. A saída é "cada adaptador passa no teste de contrato; indisponível é reportado
como indisponível". O modelo de ameaças tinha A1, A2 e A3 abertos.

## Decisão

1. **Um contrato** (`src/ryx/providers.py`): `probe` diz o estado medido agora, `generate` devolve texto, `propose`
   devolve uma ação. Cada adaptador declara o que suporta; o resto responde `unsupported`.
2. **`rules`** é o padrão: sem modelo e sem rede, entende só `TIPO ARQUIVO`.
3. **`llama`** fala com um `llama-server` (llama.cpp) que o usuário instalou e ligou. O ryx não baixa modelo, não
   instala nem inicia o servidor. Só aceita `http://127.0.0.1:PORTA` ou `http://[::1]:PORTA`, por IP; ignora proxy e
   não segue redirecionamento. A chave, se houver, vem de `RYX_LLAMA_API_KEY`, nunca da config.
4. **Saída de modelo não vira comando.** `propose` só aceita um JSON com tipo da lista e caminho dentro da pasta de
   config. O ryx mostra o comando e para: quem roda, com `--apply`, é a pessoa.
5. **Falha é falha.** Nenhum erro troca de adaptador. Com a config padrão, o gasto possível é zero.
6. **O aparelho manda.** Antes de usar o modelo, valem os limites de memória, disco, bateria e temperatura do perfil
   (ADR-0008). Em celular de perfil pessoal, ou sem saber se é móvel, só com `--yes`.
7. **`HEALTHY` quer dizer que o servidor respondeu com o modelo carregado**, não que a resposta seja boa.

8. **`claude` usa o Claude Code que a pessoa instalou e conectou**, e é o único que sai do aparelho e gasta. Por isso:
   - nasce desligado: `ai.claude_max_usd` é 0, e o valor é o teto por pergunta (até 5);
   - cada pedido exige `--share`, como no agendador;
   - roda sem ferramentas (`--tools ""`), sem hooks, plugins, MCP nem CLAUDE.md (`--safe-mode`,
     `--strict-mcp-config`), numa pasta vazia, sem gravar a sessão;
   - o pedido vai pela entrada padrão, fora da lista de processos;
   - `ryx ai status` diz `AUTHENTICATED`, não `HEALTHY`: confere a conta sem fazer pergunta.

## Consequências e limites

- O teto do `claude` é conferido pelo próprio Claude Code, pela estimativa dele: o gasto pode passar um pouco do teto e
  diferir da fatura. Não há teto por dia. Se `ANTHROPIC_API_KEY` estiver no ambiente, quem decide entre a chave e a
  assinatura é o Claude Code. Prazo estourado pode já ter custado.

- Sem streaming, ferramentas, histórico de conversa nem contagem de custo.
- A pergunta aparece na lista de processos do aparelho enquanto o `ryx` roda, porque vai como argumento dele.
- Testado com o `llama-server` 1.2.0-dev (conda-forge 13636) no Linux x86_64 e um modelo minúsculo de pesos
  aleatórios: prova a interface, não a qualidade. Modelo real e Termux: NOT VERIFIED.
- O teste com servidor real é opcional (`RYX_TEST_LLAMA_SERVER` e `RYX_TEST_GGUF`). Sem as variáveis ele pula, e no CI
  isso é NOT RUN.
- `claude` testado de verdade em 25/12/2026, com autorização do mantenedor: Claude Code 2.1.358 no Linux, 3 perguntas,
  US$ 0,037 pela estimativa. Texto, proposta estruturada e recusa de ler um arquivo plantado: PASS. No CI ele é
  testado com um `claude` falso. No Termux: NOT VERIFIED.
- Gemini e Codex ficam de fora até haver caso de uso.
