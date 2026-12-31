# Desenvolvimento

Veja primeiro o [CONTRIBUTING.md](../../CONTRIBUTING.md). Aqui ficam os detalhes técnicos do dia a dia.

## Ambiente

Python 3.11+, sem dependências em tempo de execução. Para lint, `pip install ruff` (opcional).

```sh
git clone <seu-clone> ryx-termux-toolkit && cd ryx-termux-toolkit
PYTHONPATH=src python -m ryx doctor      # roda direto da árvore
```

## Testes

```sh
python scripts/suite.py                            # tudo, em paralelo (-j 3 no celular)
python -m unittest discover -s tests -t .          # tudo, em sequência
python -m unittest tests.unit.host.test_backup          # um arquivo
python -m unittest discover -s tests/installer -t . # instaladores (exigem sh)
python scripts/prova.py                            # 66 mil casos sorteados, com falha provocada
python scripts/prova.py --sabotar                  # estraga cada proteção e exige que ela perceba
```

`scripts/prova.py` sorteia o que ninguém pensou em testar: arquivo corrompido, programa morto no
meio da gravação, disco cheio, rede que perde a resposta, mensagem forjada, serviço de IA malicioso.
As áreas ficam em `tests/prova.py`. Cada falha mostra a semente e o caso, e
`--area NOME --semente N --caso N` repete só ele. Não roda na CI: use antes de mexer em gravação,
rede, permissão ou no painel. Área nova precisa de `sabotage`, e `--sabotar` tem que percebê-la pelo
motivo certo, que aparece na linha.

| Pasta | O que cobre |
|---|---|
| `tests/unit` | funções e módulos isolados, com dependências injetadas |
| `tests/integration` | a CLI de ponta a ponta, em `RYX_HOME` temporário (`CliTestCase.ryx(...)`) |
| `tests/installer` | `install.sh`, `uninstall.sh`, `bootstrap.sh`, `scripts/` com `sh` de verdade; pacote de lançamento, atualização e interrupção |
| `tests/security` | backups hostis, varredura estática, injeção pela CLI |
| `tests/compatibility` | perfil simulado do A15; não vale como aparelho real |

Testes que precisam de POSIX, `sh`, `git` ou `bash` pulam sozinhos onde isso falta, e os 4 do `llama-server` real só rodam
com `RYX_TEST_LLAMA_SERVER` e `RYX_TEST_GGUF`. O `pip` dos testes de instalador é falso; o de verdade roda na CI. Defina
`PYTHONDONTWRITEBYTECODE=1` e `PYTHONIOENCODING=utf-8` para uma saída limpa.

## Regras do projeto

- Só biblioteca padrão. O teste de segurança falha se aparecer outro `import`.
- Sem caminho pessoal, nome de usuário ou segredo em nenhum arquivo de texto (o mesmo teste varre tudo).
- Todo comando que grava passa por `permissions.decide`.
- Código novo ou bug: escreva o teste que falha primeiro.
- Comentários e mensagens para o usuário em português do Brasil.

## Lint

```sh
sh scripts/lint.sh                                                        # ruff check e ruff format --check
shellcheck -s sh install.sh uninstall.sh bootstrap.sh scripts/*.sh
sh scripts/testar-termux.sh                                               # suíte no Termux oficial (precisa do docker)
```

A configuração do ruff está em `pyproject.toml` (`E,F,W,I,B,UP,S`). A CI roda os dois.

## Versão e notas de versão

1. Atualize `version` em `pyproject.toml` e `src/ryx/__init__.py`.
2. Escreva a seção `## [X.Y.Z] - AAAA-MM-DD` no `CHANGELOG.md`.
3. `python scripts/generate-release-notes.py X.Y.Z` imprime o texto da versão.
4. Refaça o [checklist de lançamento](RELEASE_CHECKLIST.md) no commit que vai sair. Resultado de outro commit não vale.
5. Crie a tag `vX.Y.Z` (decisão do mantenedor) e gere o pacote:

```sh
python scripts/build-release.py --ref vX.Y.Z      # dist/ryx-termux-toolkit-X.Y.Z.tar.gz e dist/SHA256SUMS
python scripts/build-release.py --check dist
```

O pacote sai do commit, com ordem, dono, modo e data fixos: o mesmo commit dá o mesmo SHA-256, em qualquer pasta.
O `.gz` depende da versão da zlib; se der diferente em outra máquina, compare o SHA-256 do `tar sem compressão`, que o
script também mostra. Ele avisa quando o commit não tem a tag da versão. Não publica nada nem assina.
