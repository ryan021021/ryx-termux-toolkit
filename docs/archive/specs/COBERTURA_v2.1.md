# Cobertura da KRAKEN MESH v2.1 no repositório (21/10/2026)

Cada seção da [v2.1](KRAKEN_MESH_v2.1.md) contra o que existe. Fonte: `grep` em `src/`, `docs/`, `install.sh`,
`uninstall.sh` e `.github/`. Ter o arquivo não é ter passado no teste: tudo aqui é **NOT VERIFIED** até rodar.

| § | Tema | Já existe | Falta |
|---|---|---|---|
| 18 F0 | Saída da fase 0 | linha de base e achados (`FASE0.md`), `THREAT_MODEL.md`, ADR-0001…0005 | **matriz de compatibilidade** (nenhum arquivo); **plano aprovado** pelo mantenedor (T103 em REVIEW) |
| 18 F1 | Runtime local | CLI (`cli.py`), config (`config.py`), log com redação (`logger.py`), estado (`state.py`), manifesto de backup (`backup.py`), install/uninstall com `--dry-run` | **fila persistente de tarefas e máquina de estados** (nenhum `queue`); tarefa limitada de exemplo (checksum/validar config); teste de recuperação após reinício. T104–T107 cobrem só capacidades, risco, sshd e fixtures |
| 18 F2–F8 | Malha, agendador, IA, Android, confiabilidade, painel, lançamento | ADR-0004 (transporte) | tudo; correto, porque só abrem depois da F1 |
| 19 | Pronto quando | `ENGINEERING_CHARTER.md` | levar a lista (estado distribuído, IA, instalador) para o checklist de revisão das tarefas ryx |
| 20 | Portões e estados PASS/FAIL/BLOCKED/NOT RUN/NOT VERIFIED | carta usa os estados; CI `lint`, `tests`, `security` | CI **nunca rodou** (F8, sem remoto). Suíte: 295 OK no Windows e no A15 (python 3.14.8, 21/10, T97) |
| 21 | Instalador | `install.sh`/`uninstall.sh` com dry-run, backup | conferir contra o contrato: plano antes de aplicar, integridade do que baixa, manifesto de instalação, remoção só do gerenciado, teste de interrupção |
| 22 | Observabilidade | capacidades com estado (ADR-0003, T104) | estados de **nó** `HEALTHY/DEGRADED/OFFLINE/BLOCKED/UNKNOWN` e severidades `INFO…CRITICAL` (nenhum no código) |
| 23 | Automação com orçamento | `modules/automation.py` | campos `max_attempts`, `cooldown_seconds`, `max_runtime_seconds`, `allow_cellular_data`, `require_charging`, `require_confirmation` (nenhum) |
| 24 | Protocolo multiagente | quadro do `celular` (TASKS, locks, escopo por tarefa, revisão cruzada) | modelo de relatório com `Tests blocked` / `Known limitations` nas entregas ryx |
| 25 | Repositório público | README, LICENSE, SECURITY, CONTRIBUTING, CHANGELOG, CODE_OF_CONDUCT; workflows com `permissions:` | commit-base local 90ba62e (T96), sem remoto; fica privado até ordem do mantenedor |
| 26 | MVP de 16 passos | — | passos 5–12 exigem **dois aparelhos suportados**: hoje só o A15 (o A13 morreu em 19/10). Sem 2º aparelho, esses passos ficam BLOCKED |

## Bloqueios que dependem do mantenedor
1. Aprovar o plano da fase 0 (T103).
2. Segundo aparelho para o MVP. Alternativa segura pela §27: o PC Windows como 2º nó só para desenvolvimento, sem
   contar como "aparelho real" no relatório de aceitação.

## Tarefas criadas no quadro do `celular` (21/10)
- T108 (BACK): fila persistente + máquina de estados + tarefa checksum + teste de reinício (fecha a F1).
- T109 (GEM-IDE-2): matriz de compatibilidade (`docs/reference/COMPATIBILITY.md`) com cada linha PASS/BLOCKED/NOT VERIFIED.
- T110 (ORQ): orçamento de automação (§23) com validação de todos os campos.
- T111 (FRONT): estados de nó e severidades (§22) no `doctor`.

## Atualização em 14/12/2026 (base `2e2f8b5`)

| Tarefa | Estado | Commit | Evidência |
|---|---|---|---|
| T111 estados de nó e severidades no `doctor` | feita; regressão de testes corrigida | `a705237`, `0ad79f2` | suíte 429 OK em Linux |
| T110 orçamento de automação (§23) | feita para validação e para `enabled` e `require_confirmation` | `3be0872` | `tests/unit/modules/test_automation.py` |
| T108 fila persistente, máquina de estados e `checksum` (F1) | feita para Linux; falta rodar no aparelho | `2e2f8b5` | `tests/unit/work/test_taskqueue.py`, `tests/integration/test_cli.py` |
| T109 matriz de compatibilidade | feita | esta atualização | `docs/reference/COMPATIBILITY.md` |
| CI (§20) | rodou pela primeira vez no PR #1; verde em `c28a9e0` (Ubuntu 3.11–3.13, macOS 3.12–3.13, lint e segurança) | `1bc5be3`, `c28a9e0` | `docs/reference/COMPATIBILITY.md`, linhas CI1 a CI3 e L4 |

Ainda aberto, pela própria matriz: rodar a fila, o orçamento e o estado do nó no A15 (linhas A15-6 e A15-7,
com `scripts/verificar-a15.sh`); e o segundo aparelho para os passos 5 a 12 do MVP (BLOCKED).

T110 completada depois: os sete campos do orçamento valem em `ryx automation run` (pausa, tomada, rede,
tentativas e limite de tempo), com 14 testes novos e 6 mutantes mortos. Limites conhecidos: o tipo de rede
não é medido, então `allow_cellular_data=false` só bloqueia rotina que declara usar rede (nenhuma embutida
usa); a tomada só é medida no Termux com termux-api; o limite de tempo não vale no Windows. A fila (T108)
continua com limites próprios por tipo de tarefa.

§21 depois: o instalador grava manifesto com SHA-256 e o `--purge` remove só pelo manifesto e só o que não mudou
(conservador no conflito), com 6 testes novos e 4 mutantes mortos. Ainda fora do contrato: aprovação antes de
mudança grande (o `install.sh` instala sem perguntar; `--dry-run` mostra o plano) e transação/rollback da cópia.

§24 e §19 depois: o modelo de PR (`.github/PULL_REQUEST_TEMPLATE.md`) tem as seções de testes bloqueados, limites
conhecidos, segurança e próximo passo, e os itens condicionais da §19 (estado persistido, instalador, IA).

## Atualização em 23/12/2026 (mesh v1, PR #2)

| Tarefa | Estado | Commit | Evidência |
|---|---|---|---|
| ADR-0004 mesh pelo OpenSSH (F2) | ACEITA pelo mantenedor; v1 feita para Linux | `7884de7` e seguintes | `docs/reference/COMPATIBILITY.md`, linha L5; `THREAT_MODEL.md`, M1 a M5 |

## Atualização em 25/12/2026 (resto da F2 no Linux, PR #2)

| Item da F2 | Estado | Evidência |
|---|---|---|
| Troca de capacidades | feito no Linux | `ryx node call ID capabilities`; `test_mesh_tasks.py::RecebeTest` |
| Envio de tarefa e resultado | feito no Linux, só `checksum` | `ryx node grant` e `submit`; `test_mesh_ssh.py::test_tarefa_remota_pelo_ssh` |
| Heartbeat | sob demanda (`ryx node check`), sem processo em segundo plano | `PresencaTest` |
| Fila offline | feito no Linux | `ryx node sync`; `test_sshd_fora_do_ar_guarda_o_pedido_e_entrega_depois` |
| Política da ADR-0002 por mensagem | feito para tarefa de leitura | `PermissaoTest` |
| sshd no `doctor` (M8) | feito; no aparelho, NOT VERIFIED (A15-9) | `test_doctor_mesh.py` |

Ainda aberto na F2: revisão de segurança independente do mesh; tarefa com efeito (exige M6 completo); e o mesh
entre dois aparelhos (MESH1, BLOCKED).

## Atualização em 25/12/2026 (F3 no Linux)

**Exceção à ordem das fases:** o mantenedor autorizou em 25/12/2026 abrir a F3 no Linux antes de a F2 cumprir a saída
(dois aparelhos reais). A F2 segue **não concluída**. Registro na ADR-0008.

| Item da F3 | Estado | Evidência |
|---|---|---|
| Elegibilidade por recurso, bateria e temperatura | feito no Linux; números não calibrados em aparelho | `test_scheduler.py::ExclusaoTest`; `test_dispatch.py::test_quem_recebe_confere_de_novo` |
| Permissão e privacidade | feito | `test_no_sem_liberacao_revogado_ou_sem_endereco_sai`; `test_sem_share_nenhum_par_e_consultado` |
| Medida desconhecida continua desconhecida | feito | `test_medida_ausente_passa_na_leve_com_aviso_e_exclui_a_pesada`; `LeituraTest` |
| Escolha pela política e explicação | feito | `OrdemTest`; `ryx scheduler explain` |
| Prioridade | feito na ordem do reenvio | `test_sync_segue_a_prioridade_e_depois_a_ordem_de_chegada` |
| Retry limitado e lease | feito: 3 nós, 20 envios; o lease é o da fila (T108) | `EntregaTest`; `test_limite_de_envios` |

Fora da F3 por enquanto: custo de transferência, prazo por tarefa, tipo de rede, reuso de modelo, orçamento e
confiabilidade recente. Nenhum tipo de tarefa pesado existe; a recusa é provada com um tipo de teste.

## Atualização em 25/12/2026 (F4 no Linux)

A saída da F4 está cumprida no Linux: os três adaptadores passam no mesmo teste de contrato e dizem quando não estão
disponíveis. Em Termux nada disso foi testado. Decisões na ADR-0009, ainda PROPOSTA.

| Item da F4 | Estado | Evidência |
|---|---|---|
| Executor determinístico | feito (`rules`) | `test_providers.py::ContratoTest` |
| Inferência local | feito no Linux (`llama`); modelo real e Termux NOT VERIFIED | `LlamaTest`; `tests/integration/test_llama_server.py`, opcional e NOT RUN no CI |
| Uma integração de agente verificada | feito (`claude`): 3 perguntas reais em 25/12/2026, autorizadas pelo mantenedor; no CI, com um `claude` falso | `ClaudeTest`; resultado na ADR-0009 |
| Indisponível reportado como indisponível | feito | `LlamaTest::test_estado`; `test_servidor_desligado_ou_que_nao_fala_http` |
| §19: credencial ausente, limite de uso, vazamento para fora, troca automática | feito | `test_falhas_viram_codigo_estavel`; `test_endereco_de_fora_nunca_abre_conexao`; `test_falha_nao_troca_de_adaptador` |

## Atualização em 26/12/2026 (F5 no Linux)

**Exceção à ordem das fases:** o mantenedor autorizou em 26/12/2026 abrir a F5 no Linux, sem contar nada como testado em
aparelho. A F5 segue **não concluída**: a saída exige aparelho real. Decisões na ADR-0010, PROPOSTA.

| Item da F5 | Estado | Evidência |
|---|---|---|
| Detecção | feito no Linux: Android, API e versão do Termux | `test_platform.py` |
| Perfis de pouca memória | feito no Linux; limite de 2 GB não calibrado | `test_pouca_memoria_aperta_o_perfil` |
| Boot opcional | script feito; no aparelho, NOT RUN (A15-12) | `test_automation.py::BootTest` |
| Interrupção segura | feito no Linux com processos reais | `test_interrupt.py` |
| Armazenamento e bateria | armazenamento no `doctor`; bateria já vinha da F3 | `AndroidChecksTest`; `ExclusaoTest` |
| Diagnóstico Android | feito no Linux; no aparelho, NOT RUN (A15-11) | `AndroidChecksTest` |
| Testes de instalar e remover | feito no Linux | `test_script_de_boot_do_ryx_sai_e_o_alterado_fica` |
| Teste em aparelho real | NOT RUN | `scripts/verificar-a15.sh` |

Fora da F5 por enquanto: horário de silêncio, limite de dados móveis e perfil `inference`.

## Atualização em 26/12/2026 (F6 no Linux)

**Exceção à ordem das fases:** F6, F7 e o preparo da F8 foram abertos no Linux em 26/12/2026 a pedido do mantenedor, antes
de a F2 e a F5 cumprirem a saída. As quatro seguem **não concluídas** sem aparelho real. Decisões da F6 na ADR-0011,
PROPOSTA.

| Item da F6 | Estado | Evidência |
|---|---|---|
| Lease persistente | feito no Linux | `test_taskqueue.py`; `test_failures.py::test_no_remoto_morto_no_meio_volta_e_termina` |
| Idempotência | feito, por chave; 50 terminadas guardadas por par | `test_coordenador_morto_entre_receber_e_gravar_a_resposta` |
| Reconciliação | parcial: só reenvio com a mesma chave | `test_mesh_tasks.py::FalhaTest` |
| Recuperação do coordenador | feito no Linux depois de sinal 9; perder o estado exige parear de novo | `test_failures.py` |
| Queda de rede | feito no Linux | `test_sshd_fora_do_ar_guarda_o_pedido_e_entrega_depois` |
| Injeção de falha | feito no Linux, com processos reais | `test_failures.py` |
| Backup e restauração | config e `state.json`; filas e pares só com `--path` | `test_backup.py` |
| Autocura | parcial: só o registro de presença | `test_registro_de_presenca_estragado_nao_estraga_o_pedido` |
| Checkpoint | fora: nenhum tipo de tarefa precisa | — |
| Dois aparelhos reais | NOT RUN | — |

Revisão de segurança do mesh, que estava aberta na F2: feita por um agente independente em 26/12/2026, com A1 a A6 e B1 a
B9 corrigidos e testados com sshd real em loopback ([achados](../../security/reviews/2026-12-26-mesh-seguranca.md)). Não substitui
revisão humana.

## Atualização em 26/12/2026 (F7 no Linux)

Decisões na ADR-0012, PROPOSTA.

| Item da F7 | Estado | Evidência |
|---|---|---|
| Ação do painel = mesma permissão da CLI | feito para a única ação, cancelar tarefa em `QUEUED` | `test_panel_data.py::CancelTest`; `test_panel_http.py::WriteTest` |
| Todo estado com fonte real ou "desconhecido" | feito no Linux | `test_panel_data.py::SnapshotTest`; `tests/integration/test_panel.py` |
| Aparelhos, histórico, capacidades, liberações e logs | feito, só leitura | idem |
| Aprovações, edição de políticas e matriz de compatibilidade | fora desta versão | ADR-0012 |
| Arquivos do painel na instalação | feito | `test_panel_package.py`; `scripts/verify-install.sh` |
| Em aparelho (Termux e navegador do Android) | NOT RUN | — |

## Atualização em 26/12/2026 (preparo da F8 no Linux)

A F8 segue **não concluída**: falta aparelho real, segundo aparelho, CI no commit que vai sair e decisões do mantenedor.
Situação item a item em [RELEASE_CHECKLIST.md](../../engineering/RELEASE_CHECKLIST.md).

| Item da F8 | Estado | Evidência |
|---|---|---|
| Artefato com integridade | feito no Linux, sem assinatura | `tests/installer/test_build_release.py` |
| Remoção e recuperação testadas | feito no Linux, a partir do pacote; em aparelho, NOT RUN | `tests/installer/test_upgrade.py` |
| Docs conferidas contra o código | feito em README, INSTALLATION, DEVELOPMENT, TROUBLESHOOTING, SECURITY e CONTRIBUTING | checklist |
| Lançamento | BLOCKED | checklist, "O que falta para lançar" |

§21: a cópia de `templates/` e `config/` agora faz backup do que altera, troca cada arquivo de uma vez e marca a
interrupção. O `install.sh` mostra o plano e pede aprovação no terminal; sem terminal, avisa e segue; `--yes` dispensa a
pergunta. Origem, pip e pasta de dados são conferidos antes do pip, e o manifesto guarda a versão e o commit
(`tests/installer/test_approval.py`). Em aparelho, NOT RUN. Limite: a integridade do pacote é conferida por quem baixa, com o
`SHA256SUMS`, sem assinatura.
