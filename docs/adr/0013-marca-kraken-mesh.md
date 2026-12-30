# ADR-0013: Marca KRAKEN MESH, só em texto por enquanto

Estado: ACEITA (26/12/2026). Substitui o nome da ADR-0006 e a proibição de material de marca da ADR-0005.

## Contexto

O `CLAUDE.md` do mantenedor adota KRAKEN MESH como projeto, com slogan, paleta e o Kraken como criatura aprovada (§11). As
ADRs 0005 e 0006 dizem o contrário: nenhum logo com o nome novo sem ADR, e `cephalomesh` como nome de trabalho. O painel já
usa KRAKEN MESH. Falta registrar a decisão.

## Decisão

1. **KRAKEN MESH é o nome do produto.** Pacote, comando e repositório continuam `ryx` / `ryx-termux-toolkit`.
2. **A marca é só texto até a arte aprovada chegar.** Nada de símbolo, letra ou desenho no lugar do Kraken (exceção: item 5). Emblema, favicon e
   ícones ficam `BLOCKED` em `assets/manifest.json`.
3. **As cores vêm de `assets/tokens.json`.** Os testes conferem que o painel e os SVG usam as mesmas.
4. As regras de uso ficam em [BRAND_GUIDE.md](../BRAND_GUIDE.md).

5. **O Kraken do painel (30/12/2026) é ilustração de tela, não emblema.** O mantenedor pediu a tela nova, e o desenho é original
   deste projeto, feito em código. Vale só dentro do painel: não vira logo, ícone nem favicon, que seguem `BLOCKED` até o
   mantenedor aprovar uma arte.

## Riscos e limites

- **Marca registrada: NOT VERIFIED.** Nada foi consultado no INPI, no EUIPO nem no USPTO. A FASE0 §3 achou conflito material
  provável: `uber/kraken`, a corretora de cripto Kraken e uma ferramenta de C2 com o mesmo nome. Faça a busca antes de divulgar.
- Se a busca reprovar o nome, trocam-se `assets/`, `src/ryx/static/`, o README e uma ADR nova; o código não depende do nome.
