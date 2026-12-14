# Matriz de compatibilidade

Base desta matriz: commit `2e2f8b5` (T108), em 14/12/2026. Vocabulário da v2.1 §20:

- **PASS**: rodou e cumpriu. Precisa de execução registrada (comando, saída, data e commit).
- **FAIL**: rodou e achou defeito.
- **BLOCKED**: falta pré-requisito (aparelho, dependência, credencial).
- **NOT RUN**: existe, mas não foi executado nesse ambiente.
- **NOT VERIFIED**: não há evidência de execução. Não conta como PASS.

Regras desta matriz:

- Evidência de um commit antigo não vale para o HEAD. A coluna *Commit* diz de qual commit é a prova.
- Fixtures de perfil (`tests/fixtures/profile_a15.json`) são **simuladas** e não contam como aparelho real.
- Mock não é Android real, e checagem de sintaxe não é integração.

## Ambientes

| Sigla | Ambiente | Onde a prova existe |
|---|---|---|
| L | Linux x86_64 (container de desenvolvimento), Python 3.13.18 | execução desta matriz, em 14/12/2026 |
| A15 | Galaxy A15 5G, Android 16, Termux sem root, aarch64, Python 3.14.8 | `docs/VERIFICATION.md` (commit `5597d76`, 21/10/2026) e `docs/adr/0003-capacidades-com-frescor.md` |
| W | Windows | nenhuma transcrição neste repositório (ver linha W1) |
| CI | workflows em `.github/workflows` | nenhuma execução registrada nesta base (ver linha CI1) |

## Matriz

| # | Ambiente | Item | Estado | Commit | Evidência | Limite |
|---|---|---|---|---|---|---|
| L1 | L | Suíte completa `python3 -m unittest discover -s tests -t .` | **PASS** | `2e2f8b5` | 429 testes, 0 falhas, 0 pulados | rodada neste ambiente apenas |
| L2 | L | Testes de instalador (`install.sh`, `uninstall.sh`, `bootstrap.sh`, `scripts/`) | **PASS** | `2e2f8b5` | incluídos em L1 | precisam de `sh`; no Windows pulam |
| L3 | L | Fila de tarefas (`ryx tasks`), incluindo recuperação após reinício de processo | **PASS** | `2e2f8b5` | 25 unitários e 3 de CLI em L1; 2 mutantes mortos | só Linux; ver A15-7 |
| L4 | L | Lint `ruff check` (E, F, W, I, B, UP, S) | **FAIL** | `2e2f8b5` | 168 achados, contra 169 no `main`: nenhum novo, dívida antiga | 168 erros pré-existentes em `src/` e `tests/`; não corrigidos nesta matriz |
| A15-1 | A15 | Suíte completa | **PASS** | `5597d76` | 320 testes em 77 s, saída 0 (`docs/VERIFICATION.md`) | commit anterior à fila, orçamento e nós (T104–T111) |
| A15-2 | A15 | `ryx --version`, `doctor`, `info`, `modules` | **PASS** | `5597d76` | `doctor`: 9 checagens `[ok]`, saída 0 | commit `5597d76` |
| A15-3 | A15 | `backup create`/`list`/`verify`/`restore` com e sem `--apply` | **PASS** | `5597d76` | `íntegro`, restauração só dentro do destino | commit `5597d76` |
| A15-4 | A15 | `shell install --apply` e idempotência | **PASS** | `5597d76` | 2ª execução: `nada a fazer` | commit `5597d76` |
| A15-5 | A15 | Capacidades: `proc.loadavg` negado e `battery.read` via termux-api | **PASS** | `95f11ec` (T104) | ADR-0003: `UNSUPPORTED` e `SUPPORTED` medidos no aparelho em 21/10 | não reexecutado no HEAD |
| A15-6 | A15 | `doctor` com nó, severidade e orçamento de automação (T110, T111) | **NOT RUN** | — | — | falta rodar no aparelho |
| A15-7 | A15 | Fila: `tasks submit`, `run` e `show` no aparelho, com reinício real | **NOT RUN** | — | só Linux (L3) | falta rodar no aparelho antes de dizer que funciona no Termux |
| A15-8 | A15 | `packages install --apply` (`pkg install`) | **NOT VERIFIED** | — | — | não há transcrição no HEAD |
| A15-9 | A15 | `server status` e checagem do sshd (T106) | **NOT VERIFIED** | — | `VERIFICATION.md` registra um aviso falso de `sv` na 1ª rodada, tratado na T106 | sem nova rodada depois da T106 |
| A15-10 | A15 | Simulação de perfil do A15 (`tests/compatibility/`) | **NOT RUN** como aparelho | `2e2f8b5` | roda em L1, mas a fixture é simulada (`_meta.simulated`) | não é prova de aparelho |
| W1 | W | Suíte no Windows | **NOT VERIFIED** | — | `docs/specs/COBERTURA_v2.1.md` cita "295 OK no Windows", sem transcrição | o mesmo documento cita 320 no A15, então os números não batem; não usar como prova |
| CI1 | CI | Workflows `lint`, `tests`, `security` | **NOT VERIFIED** | — | nenhum registro de execução nesta base | conferir a aba Actions do repositório antes de afirmar |
| PY1 | L, A15 | Python 3.11 e 3.12 (mínimo declarado 3.11) | **NOT VERIFIED** | — | testado só em 3.13.18 (L) e 3.14.8 (A15) | falta rodar em 3.11 e 3.12 |
| MESH1 | — | Dois aparelhos trocando tarefa (v2.1 §26, passos 5 a 12) | **BLOCKED** | — | só há um aparelho suportado (o A13 morreu em 19/10, segundo a COBERTURA) | precisa de segundo aparelho ou do PC como nó de desenvolvimento, sem contar como aparelho real |
| AI1 | — | Provedores de IA (`ryx ai check`) | **NOT VERIFIED** | — | `ai check` só olha `PATH` e a variável de chave; nenhum provedor foi chamado | nenhuma integração testada de ponta a ponta; nada foi pago nem chamado |

## Como reproduzir a linha L1

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONIOENCODING=utf-8 python3 -m unittest discover -s tests -t .
```

No Termux, o mesmo comando vale, com `PYTHONPATH=src` se o pacote não estiver instalado.
