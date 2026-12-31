# Estrutura do repositório

Todo arquivo tem um dono e um lugar. Esta página diz qual; `tests/unit/project/test_structure.py` cobra.

```
apps/        programas que não são Python: android/ (app do celular) e pc/ (instalador do Windows)
src/ryx/     o programa, um grupo por assunto
tests/       unit/ (espelha src/ryx), integration/, installer/, security/, compatibility/, fixtures/
docs/        guides/, reference/, architecture/, security/, engineering/, adr/, archive/
scripts/     ferramentas de quem mantém, com índice em scripts/README.md
assets/      marca e telas, listadas em manifest.json
config/      valores padrão, copiados na instalação
templates/   modelos de shell e temas, copiados na instalação
```

## Onde pôr

| É | Vai para |
|---|---|
| base sem assunto: caminho, trava, log, permissão | `core/` |
| fila, agendador, medida do aparelho | `work/` |
| fala com outro aparelho | `network/` |
| mantém o celular como servidor | `host/` |
| instala ou lista programa | `shop/` |
| conta, agente ou bot de IA | `ai/`; cada jeito de falar com uma IA, em `ai/adapters/` |
| junta vários assuntos para cuidar do servidor: vigia, diagnóstico, rotina | `ops/` |
| painel do navegador | `dashboard/`; o que ele sabe e faz, em `dashboard/service/`; a página, em `static/` |
| painel no terminal | `terminal/` |
| roda no computador | `desktop/` |
| subcomando do `ryx` | `modules/`, só com argumentos e chamadas aos grupos |
| teste de um arquivo | `tests/unit/<grupo>/test_<arquivo>.py`; do próprio repositório, em `tests/unit/project/` |
| como usar | `docs/guides/` |
| consulta: comandos, aparelhos | `docs/reference/` |
| decisão | `docs/adr/`, numerada, com linha no índice |
| texto que não vale mais, mas conta a história | `docs/archive/` |
| script de quem mantém | `scripts/`, com linha em `scripts/README.md` |

## Regras

1. **Raiz fechada.** Só entra o que é do repositório inteiro. Pasta nova na raiz pede uma ADR.
2. **Módulo solto não.** Em `src/ryx/` ficam só `cli.py`, `__main__.py` e `__init__.py`.
3. **De cima para baixo.** Um grupo só importa dos de baixo ([mapa](../architecture/DEPENDENCY_MAP.md)), sem exceção e sem círculo.
   Arquivo Python tem até 600 linhas; JavaScript, até 400. [Como acrescentar](EXTENDING.md) diz onde cada coisa nova entra.
4. **Grupo novo** só com três arquivos ou mais do mesmo assunto, descrição no `__init__.py` e linha nesta página.
5. **Nomes.** Python em inglês e minúsculas, uma palavra se der; página de `docs/` em maiúsculas; script de quem mantém em
   minúsculas. Comando, texto e comentário em português.
6. **Import** completo e por grupo: `from ryx.network import pairing`. Relativo, não.
7. **Gerado não entra.** `dist/`, `build/` e caches ficam fora do git. As telas de `assets/telas/` são a exceção: saem de
   `scripts/telas.py` e o README as usa.
8. **Config tem um dono só.**

   | De quê | Onde |
   |---|---|
   | do programa, valor padrão | `config/default.toml` e `config/modules.toml` |
   | do programa, da pessoa | `~/.config/ryx/`, nunca no repositório |
   | pacote, lint e testes | `pyproject.toml` |
   | editor e fim de linha | `.editorconfig` e `.gitattributes` |
   | CI e GitHub | `.github/`; gancho local em `.githooks/` |

   Segredo não entra em nenhuma delas: `.gitignore` barra chave e `.env`, e a varredura da suíte procura o resto.
9. **Contratos que não mudam de lugar:** `src/` (o app do celular a usa), `python -m ryx`, `install.sh`, `uninstall.sh`,
   `bootstrap.sh` e `scripts/*.sh`, que a CI chama por esse caminho.
