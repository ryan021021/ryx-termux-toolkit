# ADR-0028: Baixar do Git e pôr no ar pelo painel

Estado: ACEITA (31/12/2026). Muda o item 5 da [ADR-0026](0026-projetos-no-ar.md).

## Decisão

1. **Dois passos, nunca um só.** Baixar copia arquivos para `~/ryx-git` e não instala nem executa nada. Pôr no ar é outra
   ação, com plano e confirmação.
2. **O painel só põe no ar o que já foi baixado**, escolhido de uma lista. Pasta ou endereço direto (`deploy`) continua só no
   terminal: o navegador nunca manda um caminho.
3. **Só `https://`,** sem senha no endereço, com os ganchos do git desligados e sem submódulos.
4. **A busca é no GitHub, sem conta,** e só quando a pessoa toca em Buscar. O texto digitado sai do aparelho. O endereço de cada
   resultado é montado do nome conferido, e não do link que a resposta traz. O GitHub aceita 10 buscas por minuto.
5. **Atualizar não apaga mudança sua:** se os dois lados mudaram, o git recusa e nada muda.
6. **Apagar manda para a lixeira.** O que já está no ar continua.

## Limites

- O programa é de outra pessoa. Estrelas e licença ajudam a escolher, mas não provam que é seguro.
- No ar, ele roda com as permissões do Termux, sem isolamento.
- Repositório fechado precisa do `git` ou do `gh` no terminal.
