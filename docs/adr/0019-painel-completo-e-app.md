# ADR-0019: Painel completo, no navegador, no terminal e como app

Estado: ACEITA (30/12/2026), a pedido do mantenedor. Muda os itens 1, 4, 6, 7 e 10 da [0012](0012-painel-local.md). O resto dela vale,
inclusive escutar só em `127.0.0.1`.

## Decisão

1. **As ações vêm de uma lista fechada** (`dashboard/service/actions.py`). A página manda o nome da ação e os campos, nunca um comando. O programa é o
   próprio `ryx`, sem shell. O que grava simula primeiro, e confirmar exige o plano daquela simulação.
2. **Fica só na CLI:** pedir segredo (`grok-set`, `colab-set`, `bot setup`), cadastrar programa, parear aparelho e restaurar backup.
3. **Conversa com IA** fica na memória e some ao fechar. Sair do aparelho pede a marca em cada conversa.
4. **A mesma tela no terminal:** `ryx panel --terminal`, com as mesmas funções, sem abrir porta. Texto de fora não manda no terminal.
5. **Como app:** `ryx app install` deixa o painel no ar em `127.0.0.1:8765`, como serviço. Aí a sessão dura entre uma partida e outra
   (`state/painel.json`, 0600). Só entra quem abrir com `ryx app open`: convite de um uso, 10 minutos, guardado só como hash.
   `ryx app logout` tira todo mundo. Sem o app, vale a regra antiga: fechou o comando, acabou.
6. **Sem sessão, só saem a marca e o manifesto,** que o Android busca sem o cookie para pôr o ícone. O ícone só
   cuida de `/painel`: o Android entrega a ele todo endereço dentro do alcance, em qualquer porta, e com a raiz ele pegava a volta do login
   de outros programas.
7. **Limites por caminho:** 4 KiB para ação, 32 KiB para conversa, 4 MiB para a imagem de fundo e 1 KiB no resto.
8. **O fundo é o Kraken** enviado pelo mantenedor (`static/fundo.webp`). Outra imagem é conferida pelos primeiros bytes; SVG não entra.

## Riscos e limites

- **O app deixa o painel sempre aberto no aparelho.** Quem usa o celular desbloqueado, no navegador que entrou, manda no servidor.
- Outro servidor aberto em `127.0.0.1` no mesmo navegador recebe o cookie do painel. A loja abre por `localhost` por isso.
- Instalar o ícone pelo Chrome do Android: NOT RUN.
