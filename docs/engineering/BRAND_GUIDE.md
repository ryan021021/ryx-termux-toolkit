# Guia da marca

Vale para `assets/` e para o painel. Decisão: [ADR-0013](../adr/0013-marca-kraken-mesh.md). A busca de marca registrada ainda não foi feita.

- **Nome:** `KRAKEN MESH`. **Slogan:** `MANY DEVICES. ONE SWARM. YOUR RULES.` O comando é `ryx`.
- **O Kraken é a arte do mantenedor,** usada no fundo do painel. Não desenhe outro nem recorte este para fazer logo ou ícone: até haver
  um emblema aprovado, eles são só texto.
- **Cores:** só as de [`assets/tokens.json`](../../assets/tokens.json). Âmbar e vermelho são de estado, não de enfeite.
- **Contraste:** 4,5:1 para texto; 3:1 para borda, foco e desenho.

| Arquivo | Uso | Largura mínima |
|---|---|---|
| `assets/banner.svg` | topo do README | 320 px |
| `assets/logo.svg` | marca quadrada de texto; não serve de favicon | 48 px |
| `assets/terminal-preview.svg` | saída real de `ryx ai status` | 867 px |
| `assets/kraken.jpg` | arte original; o painel usa a cópia `src/ryx/static/fundo.webp` | 390 px |

## Mudar um arquivo ou uma cor

1. Mude o SVG e a entrada dele em `assets/manifest.json`. Cor nova: mude `assets/tokens.json` e
   `src/ryx/static/panel.css` juntos.
2. Se a saída de `ryx ai status` mudou, atualize `terminal-preview.svg` com o texto de verdade.
3. Rode as conferências e olhe a imagem em fundo claro e escuro, no tamanho mínimo:

```sh
python scripts/validate-assets.py
python -m unittest tests.unit.project.test_brand_assets
```

O validador só lê. Ele não julga beleza nem leitura.
