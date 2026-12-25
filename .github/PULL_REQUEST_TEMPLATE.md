## O que muda

## Por quê

## Como foi testado

Comandos rodados e o resultado observado (PASS, FAIL, BLOCKED, NOT RUN ou NOT VERIFIED). Nunca inventar saída.

- [ ] `python -m unittest discover -s tests -t .` passa
- [ ] teste novo que falhava antes da mudança
- [ ] `python -m ruff check .` sem achados
- [ ] nada grava sem `--apply`; ação sensível exige `--yes`
- [ ] sem dependência fora da biblioteca padrão
- [ ] `CHANGELOG.md` atualizado (seção *Não lançado*)

Quando se aplica (v2.1 §19):

- [ ] estado persistido: reinício, entrega duplicada e dono de tarefa velho testados
- [ ] instalador: interrupção, config preexistente do usuário e remoção só do que é gerenciado testados
- [ ] IA: credencial ausente, rate limit e nenhum fallback pago automático testados

## Testes que falharam, bloqueados ou não rodados

O que não rodou e por quê (sem aparelho, sem rede, sem credencial). Mock não é Android real.

## Limites conhecidos

## Segurança

Permissões, caminhos, segredos e o que muda no que pode ser gravado ou executado.

## Próximo passo
