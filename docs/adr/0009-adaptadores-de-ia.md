# ADR-0009: Adaptadores de IA, com contrato único, local e sem troca automática

Estado: PROPOSTA (25/12/2026). Dois adaptadores implementados; a integração com um agente externo ainda não.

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
5. **Falha é falha.** Nenhum erro troca de adaptador. Não existe adaptador pago, então o gasto possível é zero.
6. **O aparelho manda.** Antes de usar o modelo, valem os limites de memória, disco, bateria e temperatura do perfil
   (ADR-0008). Em celular de perfil pessoal, ou sem saber se é móvel, só com `--yes`.
7. **`HEALTHY` quer dizer que o servidor respondeu com o modelo carregado**, não que a resposta seja boa.

## Consequências e limites

- Sem streaming, ferramentas, histórico de conversa nem contagem de custo.
- A pergunta aparece na lista de processos do aparelho enquanto o comando roda, porque vai como argumento.
- Testado com o `llama-server` 1.2.0-dev (conda-forge 13636) no Linux x86_64 e um modelo minúsculo de pesos
  aleatórios: prova a interface, não a qualidade. Modelo real e Termux: NOT VERIFIED.
- O teste com servidor real é opcional (`RYX_TEST_LLAMA_SERVER` e `RYX_TEST_GGUF`). Sem as variáveis ele pula, e no CI
  isso é NOT RUN.
- Integração com agente externo (Claude Code, Gemini, Codex): BLOCKED até o mantenedor autorizar, porque testar de
  verdade gasta a assinatura ou os créditos dele.
