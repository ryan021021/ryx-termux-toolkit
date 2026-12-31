# Matriz de compatibilidade

Base desta matriz: commit `c28a9e0`, em 14/12/2026 (a suíte local e o CI rodaram nele). Vocabulário da v2.1 §20:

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
| A15 | Galaxy A15 5G, Android 16, Termux sem root, aarch64, Python 3.14.8 | `docs/engineering/VERIFICATION.md` (commit `5597d76`, 21/10/2026) e `docs/adr/0003-capacidades-com-frescor.md` |
| TX | Termux oficial em contêiner (`termux/termux-docker:x86_64`), Python 3.14.11, OpenSSH 10.6p2. Não é Android nem conta como aparelho | `sh scripts/testar-termux.sh`, em 28/12/2026 |
| W | Windows | nenhuma transcrição neste repositório (ver linha W1) |
| CI | GitHub Actions: `ubuntu-latest` e `macos-latest`, Python 3.11, 3.12 e 3.13 | PR #1, execuções `tests` 49302388580, `lint` 49302388607 e `security` 49302388519 |

## Matriz

| # | Ambiente | Item | Estado | Commit | Evidência | Limite |
|---|---|---|---|---|---|---|
| L1 | L | Suíte completa `python3 -m unittest discover -s tests -t .` | **PASS** | `c28a9e0` | 429 testes, 0 falhas, 0 pulados | — |
| L1b | L | Suíte completa e bateria sorteada em Ubuntu (WSL) | **PASS** | `59bc4c0` | 31/12/2026: 1506 testes, 27 pulados, 0 falhas; 136.748 casos sorteados em duas sementes, nas 19 áreas; 19 de 19 proteções estragadas foram percebidas | os testes novos do app (`0ef7ae9`) rodaram à parte: 20 de 20 |
| L1c | L | Suíte completa como root e com o `llama-server` | **PASS** | `aef9aaf` | 31/12/2026: 1650 testes, 0 falhas, 6 pulados | inclui os passos 5 a 12 do MVP entre duas redes virtuais, que a CI pula |
| L2 | L | Testes de instalador (`install.sh`, `uninstall.sh`, `bootstrap.sh`, `scripts/`) | **PASS** | `c28a9e0` | incluídos em L1 | precisam de `sh`; no Windows pulam |
| L3 | L, CI | Fila de tarefas (`ryx tasks`), incluindo recuperação após reinício de processo | **PASS** | `c28a9e0` | 25 unitários e 3 de CLI em L1 e no CI; 2 mutantes mortos | ainda não rodou no aparelho; ver A15-7 |
| L4 | L, CI | Lint: `ruff check .`, `ruff format --check .`, `ruff --select S src` e `shellcheck -s sh` | **PASS** | `c28a9e0` | sem achados no Linux e nos jobs `ruff`, `security-tests` e `shellcheck` do CI | no `main` (`b5bad41`) eram 169 achados e 32 arquivos fora do formato |
| A15-1 | A15 | Suíte completa | **PASS** | `59bc4c0` | 31/12/2026: 1506 testes em 474 s, 4 por vez, 13 pulados, 0 falhas; depois, os 20 testes do app Android em `0ef7ae9` | antes: `56884c8`, 1444 testes |
| A15-18 | A15 | Bateria sorteada e sabotagem (`scripts/prova.py`) | **PASS** | `77cc75c` | 68.314 casos nas 18 áreas em 156 s; 18 de 18 proteções estragadas foram percebidas | não prova o que nenhuma área cobre |
| A15-2 | A15 | `ryx --version`, `doctor`, `info`, `modules` | **PASS** | `5597d76` | `doctor`: 9 checagens `[ok]`, saída 0 | commit `5597d76` |
| A15-3 | A15 | `backup create`/`list`/`verify`/`restore` com e sem `--apply` | **PASS** | `5597d76` | `íntegro`, restauração só dentro do destino | commit `5597d76` |
| A15-4 | A15 | `shell install --apply` e idempotência | **PASS** | `5597d76` | 2ª execução: `nada a fazer` | commit `5597d76` |
| A15-5 | A15 | Capacidades: `proc.loadavg` negado e `battery.read` via termux-api | **PASS** | `95f11ec` (T104) | ADR-0003: `UNSUPPORTED` e `SUPPORTED` medidos no aparelho em 21/10 | não reexecutado no HEAD |
| A15-6 | A15 | `doctor` com nó, severidade e orçamento de automação (T110, T111) | **PASS** | `56884c8` | 10 checagens `[ok]`, nó DEGRADED por sinal 9 possível, saída 0 | orçamento só pela suíte |
| A15-7 | A15 | Fila: `tasks submit`, `run` e `show` no aparelho, com reinício real | **NOT RUN** | — | só Linux (L3) | falta rodar no aparelho antes de dizer que funciona no Termux: `testar-no-aparelho.sh`, fechar o Termux, `testar-no-aparelho.sh` |
| A15-8 | A15 | `packages install --apply` (`pkg install`) | **NOT VERIFIED** | — | — | não há transcrição no HEAD |
| A15-9 | A15 | `server status` e checagem do sshd (T106) | **NOT VERIFIED** | — | `VERIFICATION.md` registra um aviso falso de `sv` na 1ª rodada, tratado na T106 | sem nova rodada depois da T106 |
| A15-10 | A15 | Simulação de perfil do A15 (`tests/compatibility/`) | **NOT RUN** como aparelho | `2e2f8b5` | roda em L1, mas a fixture é simulada (`_meta.simulated`) | não é prova de aparelho |
| A15-11 | A15 | Diagnóstico do Android no `doctor` (API, sinal 9, armazenamento) | **PASS** | `bf76d79` | Termux, Android 16, Python 3.14: 65 GB livres, sinal 9 avisado; suíte completa com 1233 testes, 0 falhas, 12 pulados | — |
| A15-12 | A15 | Início no boot pelo Termux:Boot (`ryx automation boot`) | **NOT RUN** | — | só o arquivo gerado foi testado, no Linux | exige o app Termux:Boot, perfil `worker` e religar o aparelho |
| A15-13 | A15 | Instalar, atualizar e remover a partir do pacote | **NOT RUN** | — | só Linux (L7) e contêiner (TX1) | falta rodar no aparelho: `sh scripts/testar-no-aparelho.sh` |
| A15-14 | A15 | Painel (`ryx panel`) no Termux | **PASS** | `d238377` | Chrome do aparelho e navegador do PC a 390 px: 19 seções sem rolagem lateral, com dados reais; pelos botões, criou agente e fez backup, restaurado à parte com o agente de volta; leitura do estado: 2,7 s na primeira vez e menos de 0,1 s depois | serviço, loja e apagar não foram exercidos pelos botões no aparelho |
| A15-15 | A15 | Celular como servidor: `ryx server` e botões do painel | **NOT RUN** | — | só contêiner (TX3) | os serviços entram em `sh scripts/testar-no-aparelho.sh`, num supervisor à parte; SSH, boot e botões do painel, à mão. Exige `pkg install termux-services` |
| A15-16 | A15 | Bot do Telegram: `ryx bot setup`, no ar como serviço, `/estado` e religar um serviço | **NOT RUN** | — | só com servidor falso da API (`tests/unit/ai/test_bot.py`) | à mão, por [AGENTES.md](../guides/AGENTES.md); o Telegram real também é NOT RUN |
| A15-17 | A15 | Loja, agentes e Grok | **NOT RUN** | — | só com apt, modelo e xAI falsos | instalar um app, pôr um agente no ar e usar uma chave da xAI |
| A15-19 | A15 | App Android (`apps/android/`, ADR-0029) | **PASS** em parte | `5b3d2f4` | no Android 16, com o Termux já instalado: preparou o servidor, abriu o painel pelo ícone e, quatro vezes seguidas, um app mais novo atualizou o servidor sozinho sem mexer nos outros 9 serviços; janelas em tela cheia com a letra do sistema em 115% | NOT RUN: celular sem Termux, volta atrás de versão que não sobe, outros aparelhos e versões do Android |
| A15-20 | A15 | Logins (ADR-0020) | **PASS** em parte | `5b3d2f4` | pelo app, o login do Codex foi até o fim com conta de verdade, pelo Chrome do aparelho e sem código, e `codex doctor` conectou no serviço com ela; `ryx accounts login` abriu o login oficial do Claude Code; Kilo e Pollinations aceitaram o começo e recusaram código falso | NOT VERIFIED: os outros programas, Kilo e Pollinations até o fim com conta de verdade; o login do Codex por código foi recusado pela OpenAI, que exige ligar a opção na conta |
| A15-21 | A15 | Loja e dados dos apps (ADR-0030) | **PASS** em parte | `a8f0026` | 31/12/2026, com o Shiori: `store install --serve` deixou no ar em 13 s e a página respondeu; cópia, volta e desinstalação conferidas; os outros 9 serviços seguiram no ar; memória de cada serviço na tela do app | NOT RUN: os toques destes botões no app. SFTPGo só abriu a página, fora da loja; os outros oito apps novos não foram abertos |
| A15-22 | A15 | Loja: npm, PyPI e fontes inteiras (ADR-0031 e 0032) | **PASS** em parte | `5df1c9b` | 31/12/2026: OpenClaw no ar em 180 s (200, 469 MB), Qwen Code em 24 s, Node-RED, Gemini CLI, Radicale, TiddlyWiki e gallery-dl instalados e removidos; TUR ligada com 638 pacotes e prioridade menor que a do Termux, um programa dela instalado e removido, e as fontes voltaram a como estavam | NOT RUN: os toques destes botões no app; programa com janela; fonte de root |
| A15-23 | A15 e PC com Windows | Entrar na rede por código (ADR-0033) | **PASS** em parte | `72e7f05` e a correção seguinte | 31/12/2026, pelo Wi-Fi da casa: recusa vale; com o sim, os dois registrados em 5,7 s; código usado não serve de novo; ping e status respondem; serviços barrados sem permissão e vistos com ela; tirar da rede valeu nos dois lados e o `authorized_keys` voltou igual, conferido por soma | NOT RUN: dois celulares, o caminho pela tela do app no aparelho, a troca de endereço de verdade, VPN |
| A15-24 | A15 e PC com Windows | O PC controla o A15 (ADR-0034) | **PASS** em parte | cópia de teste, commit desta linha | 31/12/2026, pelo Wi-Fi da casa: código do QR lido, recusa vale, com o sim juntos em 6,6 s; sem permissão o painel não abre; com ela, túnel em 3 s com o `ssh` do Git e com o do Windows; convite não serve duas vezes; outra porta do celular recusada; terminal recusado; túnel derrubado volta sozinho; tirar a permissão derruba com o túnel aberto; `authorized_keys` igual no fim, por soma. `test_mesh_ssh.py`: 16 de 16 com o sshd do Termux | NOT RUN: ler o QR pela câmera do aparelho (o código foi passado por comando), dois celulares, Linux no PC |
| A15-25 | A15 | Conjunto da loja sobe inteiro (`store kit nuvem --serve`) | **PASS** | cópia de teste, commit desta linha | 31/12/2026: SFTPGo e Shiori instalados e os três no ar em 26 s, com as três portas respondendo; um parado voltou ao repetir, sem mexer nos outros; removidos, a lista de pacotes ficou igual | NOT RUN: os outros conjuntos inteiros, e o toque pelo app no aparelho |
| PC-1 | PC com Windows 11 | Instalador do Kraken (ADR-0034) | **PASS** em parte | commit desta linha | 31/12/2026: instalado de verdade, com os dois atalhos e o registro, e aberto pelo ícone. Numa pasta de teste: instala, atualiza por cima e desinstala sem levar arquivo que não é dele | NOT RUN: desinstalar pelo Windows, outro PC, PC sem Python e o aviso de autor desconhecido ao baixar |
| TX1 | TX | Suíte completa, doctor, fila, instalar, reinstalar e remover, com `testar-no-aparelho.sh` | **PASS** | `4f44517` | 933 testes, 0 falhas, 10 pulados; antes da correção, `install.sh` e `bootstrap.sh` paravam sem `TMPDIR` | o diagnóstico do Android (A15-11) dá FAIL, porque a imagem não informa a versão do Android |
| TX2 | TX | Painel instalado e aberto no Chromium do computador, com tela de celular simulada | **PASS** | `4f44517` | 7 páginas sem erro nem rolagem lateral; cancelar tarefa mudou a fila; endereço já usado responde 401 | o navegador do Android não foi testado (A15-14) |
| TX3 | TX | Servidor: SSH só com chave, serviço criado, morto e religado, supervisor de volta depois de reiniciar, botões do painel | **PASS** | `07107f4` | senha recusada e chave aceita; site respondeu depois do reinício do contêiner; 5 ordens dadas pelo Chromium | bateria, carga e encerramento pelo Android não existem no contêiner |
| TX4 | TX | Mesh entre dois contêineres, passos 5 a 12 (`testar-mesh-termux.sh`) | **PASS** | `a4e8cbc` | 10 de 10 checagens | não conta como dois aparelhos (MESH1) |
| TX5 | TX | Suítes e serviços do ryx num supervisor à parte (`testar-termux.sh`) | **PASS** | `cb38052` | 988 testes, 0 falhas, 9 pulados; serviço morto com sinal 9 voltou; `testar-no-aparelho.sh` completo nas duas etapas | não conta como aparelho |
| TX6 | TX | Roteiro de casa (`testar-mesh-em-casa.py`) entre dois contêineres, com a rede desligada no meio da tarefa | **PASS** | commit que criou esta linha | 14 de 14 checagens, 7 por lado; nenhum sshd nem pasta temporária sobra | quem apertou Enter foi um script; não conta como dois aparelhos (MESH1) |
| TX7 | TX | O mesmo do TX5, com o bot | **PASS** | `d77dbac` | 1021 testes, 0 falhas, 9 pulados; serviços: 8 de 8 checagens | o Telegram é um servidor falso; não conta como aparelho |
| TX8 | TX | O mesmo do TX7, depois da reorganização, com loja, agentes e app | **PASS** | `4bf26e7` | 31/12/2026: 1650 testes, 0 falhas, 16 pulados; serviços: 8 de 8 checagens | no `0d8d072` eram 9 falhas, todas dos testes (`/bin/sh` e `os.link` não existem lá); não conta como aparelho |
| W1 | W | Suíte no Windows | **NOT VERIFIED** | — | `docs/archive/specs/COBERTURA_v2.1.md` cita "295 OK no Windows", sem transcrição | o mesmo documento cita 320 no A15, então os números não batem; não usar como prova |
| CI1 | CI | Suíte e instalação isolada em `ubuntu-latest` com Python 3.11, 3.12 e 3.13 | **PASS** | `c28a9e0` | job `unittest` de cada versão com sucesso | — |
| CI2 | CI | Suíte e instalação isolada em `macos-latest` com Python 3.12 e 3.13 | **PASS** | `c28a9e0` | job `unittest` de cada versão com sucesso | no `4507f16` o 3.13 falhava: `bootstrap.sh` ignorava `$TMPDIR` no macOS (corrigido em `c28a9e0`) |
| CI3 | CI | Suíte e instalação isolada em `macos-latest` com Python 3.11 | **PASS** | `ba7e04e` | job `unittest (macos-latest, 3.11)` 151704348145: `Ran 429 tests`, `OK` | `ba7e04e` só muda documentação em relação a `c28a9e0`; o job do 3.11 no `c28a9e0` ficou na fila e não rodou |
| PY1 | CI | Python 3.11 e 3.12 (mínimo declarado 3.11) | **PASS** | `c28a9e0` | CI1, CI2 e CI3 (Ubuntu 3.11 e 3.12, macOS 3.11 e 3.12) | 3.14 só no A15 (`5597d76`); no Termux só 3.14.8 foi medido |
| L5 | L, CI | Mesh v1 (`ryx node`): pareamento, revogação, RPC tipado, tarefa remota, fila de saída e sshd real em 127.0.0.1 com dois nós na mesma máquina | **PASS** | `7884de7` e seguintes | 77 unitários e 8 de ponta a ponta no Linux; 32 mutantes mortos; a primeira parte (sem tarefa remota) também no CI Ubuntu (3.11, 3.12, 3.13) | não é aparelho; no macOS o teste de ponta a ponta pula se o sshd de teste não subir |
| L6 | L | Interrupção: SIGHUP, SIGTERM e sinal 9 em processos reais no meio de uma tarefa e com a trava na mão | **PASS** | commit que criou esta linha | `tests/integration/test_interrupt.py` | não é o encerramento feito pelo Android |
| L7 | L | Pacote de lançamento: gerar, conferir, instalar, atualizar, interromper com `kill -9`, voltar à versão anterior e remover, com `pip` real em venv | **PASS** | `ce15256` | `docs/engineering/RELEASE_CHECKLIST.md`; `tests/installer/test_build_release.py` e `test_upgrade.py` | `pip install --user` só no CI |
| L8 | L | Painel (`ryx panel`): servidor, permissões e página no Chromium | **PASS** | `1b455f3` | testes de `test_panel*`; página conferida no Chromium a 1280, 390 e 340 px, com dados, vazia, com muitos pares e com o painel fora do ar | Firefox, Safari, leitor de tela e macOS: NOT RUN |
| L9 | L | Falhas do mesh e correções da revisão de segurança, com OpenSSH 9.6p1 e os dois nós na mesma máquina | **PASS** | `d980e2e` | `test_failures.py`, `test_mesh_ssh.py` | no Windows, sem `flock`, não há teto de conexões por par nem prazo de leitura; não rode duas versões sobre a mesma pasta |
| MESH1 | — | Dois aparelhos trocando tarefa (v2.1 §26, passos 5 a 12) | **NOT RUN** | — | roteiro pronto: `scripts/testar-mesh-em-casa.py` ([guia](../guides/TESTE_EM_CASA.md)), provado só entre duas redes virtuais do Linux e entre dois contêineres (TX6) | exige dois aparelhos no mesmo Wi-Fi; PC pelo WSL serve de nó de desenvolvimento, sem contar como aparelho real |
| MESH2 | A15 e W | PC com Windows e A15 no mesmo mesh, por SSH de verdade | **PASS** | `56884c8` | ping em 3 s; tarefa recusada sem liberação e feita depois dela, com o mesmo SHA-256; ligação cortada, tarefa guardada e entregue na volta; IA pedida pelo celular e respondida no PC; revogação derruba a conexão aberta | ligação pelo cabo (`adb forward`), não pelo Wi-Fi; IA de mentira; entre dois celulares segue NOT RUN |
| AI1 | L | Adaptadores de IA: `llama` com um `llama-server` real e `claude` com 3 perguntas reais | **PASS** | `0146e1e` e o do adaptador `claude` | ADR-0009 e COBERTURA (F4) | modelo minúsculo, sem medir qualidade; em Termux, NOT RUN |

## Como reproduzir a linha L1

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONIOENCODING=utf-8 python3 -m unittest discover -s tests -t .
```

No Termux, o mesmo comando vale, com `PYTHONPATH=src` se o pacote não estiver instalado.

O macOS não é alvo do ryx (o alvo é Termux); ele entra na matriz porque o CI roda nele e porque achou um
defeito real de portabilidade no `bootstrap.sh`.
