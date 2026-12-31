# ADR-0021: Um aparelho pensa pelo outro

Estado: ACEITA (31/12/2026), a pedido do mantenedor. Usa o transporte da [0004](0004-transporte-do-mesh.md) e a ordem da
[0008](0008-agendador.md).

## Contexto

O celular fica ligado o dia todo, mas pesa pouco. O computador tem memória e placa de vídeo, mas dorme, muda de rede e costuma ser Windows.

## Decisão

1. **Quem ajuda é que chama.** O computador abre a conexão com o celular, espera até 20 s por uma pergunta, responde com um modelo dele e
   chama de novo. Assim ele não precisa de porta aberta, endereço fixo nem servidor SSH.
2. **O dono libera cada ajudante**, com `ryx node grant PAR responder`. Isso não dá direito de mandar tarefa.
3. **Só modelo que roda no próprio ajudante.** Emprestar conta na nuvem levaria a pergunta para fora sem a pessoa saber.
4. **A melhor máquina tem a vez primeiro**: na tomada, com menos fila e mais memória. Se ela não pegar em 3 s, vale quem chegar.
5. **Quem some perde a vez.** O ajudante dá sinal a cada 20 s enquanto pensa. Sem sinal, a pergunta volta para a fila. Se todos falharem, a
   resposta é erro na hora, não uma espera até o prazo.
6. **Par só para chamar.** `ryx node pair --call-only` grava o par sem dar entrada a ele: nenhuma linha no `authorized_keys`, e o RPC recusa.
   No Windows é sempre assim, porque lá o ryx não mexe no servidor SSH.
7. **Para agente e bot é só mais uma IA**, chamada `mesh`.

## Limites

- A pergunta pode ser respondida duas vezes se um ajudante voltar depois de perder a vez; só a resposta de quem está com ela é aceita.
- No máximo 20 perguntas esperando, e 40 KiB por pergunta: o começo de uma conversa longa é cortado.
- Provado com cabo falso e quedas provocadas. Entre aparelhos reais, NOT VERIFIED.
