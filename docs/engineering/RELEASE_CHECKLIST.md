# Checklist de lançamento

**Resultado em 29/12/2026: não dá para lançar.** A saída da fase 8 é "checklist completo, limitações documentadas,
portões passando" ([v2.1 §18](../archive/specs/KRAKEN_MESH_v2.1.md)). O checklist não está completo: nada da versão atual rodou em
aparelho, e só há um aparelho. O preparo que cabe no Linux está feito.

- Commit conferido: `d77dbac`. Depois dele entrou o PR 10 (roteiro do mesh entre dois aparelhos), então os portões
  precisam rodar de novo no commit que vai sair. Os ensaios de recuperação à mão são anteriores: `ce15256`
  e `1d2575a`.
- Máquina: Linux x86_64, Python 3.13.18, git 2.43.0. Onde diz "ensaio", foi uma pasta temporária com venv e `pip` de verdade.
- **PASS** só com comando rodado nesse commit. **FAIL**: rodou e achou defeito. **BLOCKED**: falta algo fora do código.
  **NOT RUN**: existe e não foi rodado. **NOT VERIFIED**: sem prova neste commit.
- Commit novo zera a tabela: rode de novo antes de lançar.

## O que falta para lançar

| Falta | De quem depende |
|---|---|
| Rodar a versão atual no A15 (`sh scripts/testar-no-aparelho.sh`, fechar o Termux, o mesmo comando de novo) | mantenedor, com o aparelho |
| Testar o bot com o Telegram real, no aparelho ([AGENTES.md](../guides/AGENTES.md)) | mantenedor, com o token dele |
| Segundo aparelho para os passos 5 a 12 do MVP, com `scripts/testar-mesh-em-casa.py` ([guia](../guides/TESTE_EM_CASA.md)); sem ele, não lançar como runtime distribuído (§26) | mantenedor |
| CI verde no commit que vai sair, com os três jobs do macOS | push e execução da CI |
| Ligar o relato privado de vulnerabilidade no GitHub (*Settings* → *Security*): o [SECURITY.md](../../SECURITY.md) manda usar, e está desligado | mantenedor |
| Criar a tag `v0.1.0` e pôr a data na seção do `CHANGELOG.md`, só depois do teste no aparelho | mantenedor |
| Conferir a marca KRAKEN MESH no INPI, EUIPO e USPTO antes de divulgar ([ADR-0013](../adr/0013-marca-kraken-mesh.md)) | mantenedor |

## Entregas da fase 8

| Entrega | Estado | Evidência | Limite |
|---|---|---|---|
| Docs de instalação | **PASS** | os comandos de [INSTALLATION.md](../guides/INSTALLATION.md) rodaram no ensaio e em `RYX_HOME` temporário | no Termux, NOT RUN |
| SECURITY | **FAIL** | `gh api repos/.../private-vulnerability-reporting` responde `{"enabled":false}` | o texto existe; o canal principal que ele indica, não |
| Modelo de ameaças | **PASS** | [THREAT_MODEL.md](../security/THREAT_MODEL.md) cobre mesh (M1 a M12), painel (P1 a P7), servidor e bot (S1 a S6) | revisão feita por agente de IA; revisão humana, NOT RUN |
| Arquitetura | **PASS** | [ARCHITECTURE.md](../architecture/SYSTEM_OVERVIEW.md) descreve os módulos que `ryx modules` lista | — |
| CONTRIBUTING | **PASS** | venv, `pip install -e ".[dev]"`, testes e lint, na ordem do arquivo | no ensaio, com internet |
| Licença | **PASS** | `LICENSE` MIT, igual ao `pyproject.toml`; vai no pacote | nenhuma dependência a conferir |
| CHANGELOG | **PASS** | `generate-release-notes.py 0.1.0` traz tudo; versão 0.1.0 e pacote sem assinatura decididos em 26/12/2026 | falta a data, que é a da tag |
| Checagens reproduzíveis | **PASS** | seção "Portões" abaixo, com os comandos | — |
| Artefato com integridade | **PASS** | `build-release.py` com Python 3.13 e 3.11: mesmos bytes; `sha256sum -c` e `--check` recusam cópia adulterada | sem assinatura: não prova quem fez |
| Remoção testada | **PASS** | ensaio: `.bashrc` volta ao original, pacote e pasta de dados saem, e o estado continua lá, com o token do bot; a saída avisa | no Termux, NOT RUN |
| Recuperação testada | **PASS** | ensaio: `kill -9` em 7 pontos da atualização, instalação sem internet, pasta de dados apagada, volta à versão anterior | no Termux, NOT RUN |

### Pacote conferido

```text
ryx-termux-toolkit-0.1.0.tar.gz
sha256:                      63baae38299ead7070c8d9e71d63b12896adb51160d24efb773a253b5b750ecf
tar sem compressão, sha256:  2e7f25cce54d07a9f90608564bb1ff1623050a8ca38120c386c413511f210803
```

Para repetir: `python scripts/build-release.py --ref d77dbac`. É um ensaio, não um lançamento: o commit não tem tag.

## Portões

| Portão | Comando | Estado | Resultado |
|---|---|---|---|
| Testes unitários | `python3 -m unittest discover -s tests/unit -t .` | **PASS** | 759 testes, nenhum pulado; também no Python 3.11 |
| Segurança | o mesmo com `tests/security` | **PASS** | 84 testes, nenhum pulado; também no Python 3.11 |
| Integração | o mesmo com `tests/integration` | **PASS** | 67 testes, nenhum pulado, como root e com o `llama-server`; sem os dois, 9 são pulados |
| `llama-server` real | `tests/integration/test_llama_server.py` | **PASS** | os 4 testes, dentro dos 67 acima, com `RYX_TEST_LLAMA_SERVER` e `RYX_TEST_GGUF` |
| Instaladores e pacote | o mesmo com `tests/installer` | **PASS** | 106 testes, nenhum pulado; `pip` falso |
| Perfil simulado do A15 | o mesmo com `tests/compatibility` | **PASS** | 5 testes; não vale como aparelho |
| Lint | `ruff check .`, `ruff format --check .`, `ruff check --select S src` | **PASS** | sem achados |
| Scripts de shell | `shellcheck -s sh install.sh uninstall.sh bootstrap.sh scripts/*.sh` | **PASS** | sem achados |
| Arquivos da marca | `python scripts/validate-assets.py` | **PASS** | 3 arquivos, nenhum problema |
| Termux oficial em contêiner | `sh scripts/testar-termux.sh` | **PASS** | 1021 testes, 0 falhas, 9 pulados na integração, e os serviços com o runit de verdade; não vale como aparelho |
| CI neste commit | `tests`, `lint` e `security` | **NOT RUN** | sem resultado quando esta página foi escrita |
| `pip install --user` fora de venv | job "Instalação isolada" da CI | **NOT RUN** | localmente o `pip` só rodou dentro de venv |
| macOS neste commit | CI | **NOT RUN** | os três jobs passaram no `9752ba1` |

## MVP em 16 passos (§26)

"Linux" é uma máquina só. Os passos 5 a 12 rodam entre dois network namespaces ligados por um cabo virtual, cada nó com IP,
HOME e `sshd` próprios (`tests/integration/test_mvp_lan.py`, precisa de root; a CI pula). Isso **não** conta como aparelho
real. Abaixo, "LAN" é esse arquivo.

| # | Passo | Linux | Aparelho | Evidência no Linux |
|---|---|---|---|---|
| 1 | Instalar sem VPS | **PASS** | **NOT RUN** | ensaio a partir do pacote; `verify-install.sh` saiu com 0 |
| 2 | Diagnóstico e capacidades | **PASS** | **NOT RUN** | `ryx doctor` e `ryx scheduler facts`; o que não foi medido aparece como `não medido` |
| 3 | Tarefa local limitada | **PASS** | **NOT RUN** | ensaio: `ryx tasks submit checksum` e `run`, `SUCCEEDED` |
| 4 | Reiniciar e recuperar o histórico | **PASS** | **NOT RUN** | `test_envio_fica_na_fila_e_sobrevive_a_reinicio`; reinício do processo, não do sistema |
| 5 | Parear o segundo aparelho | **PASS** | **BLOCKED** | `test_ping_e_status_pelo_ssh`; LAN: `test_passos_5_a_8_parear_conferir_enviar_e_receber` |
| 6 | Conferir identidade e permissões | **PASS** | **BLOCKED** | `test_impressao_digital_errada_nao_pareia`, `test_chave_de_host_diferente_nao_conecta`; LAN: o mesmo do passo 5 |
| 7 | Enviar tarefa pela LAN | **PASS** | **BLOCKED** | LAN: o mesmo do passo 5; rede virtual, não Wi-Fi |
| 8 | Receber e validar o resultado | **PASS** | **BLOCKED** | `test_tarefa_remota_pelo_ssh`; LAN: o mesmo do passo 5 |
| 9 | Desligar o worker no meio | **PASS** | **BLOCKED** | LAN: `test_passos_9_e_10_worker_morto_no_meio_da_tarefa` e `test_passos_9_e_10_cabo_solto_no_meio_da_tarefa`; sinal 9 e link derrubado, não corte de energia |
| 10 | Estado correto e retry seguro | **PASS** | **BLOCKED** | `test_sshd_fora_do_ar_guarda_o_pedido_e_entrega_depois`, `test_sinal_9_no_meio_da_tarefa_espera_o_prazo_sem_rodar_em_dobro`; LAN: os dois do passo 9 |
| 11 | Tarefa incompatível rejeitada | **PASS** | **BLOCKED** | `test_no_incompativel_sai_pelo_que_anunciou`; LAN: `test_passo_11_tarefa_incompativel_e_rejeitada`, com exigência posta pelo teste |
| 12 | Par revogado não reconecta | **PASS** | **BLOCKED** | `test_revogado_nao_entra_nem_com_a_linha_de_volta`; LAN: `test_passo_12_par_revogado_nao_reconecta` |
| 13 | Modelo externo desligado é rejeitado | **PASS** | **NOT RUN** | `test_claude_so_com_teto_e_share`, `test_teto_zero_desliga_e_nem_chama` |
| 14 | Logs sem segredo | **PASS** | **NOT RUN** | `test_arquivo_de_log_nao_leva_segredo`, `test_json_formatter_mascara_segredos_no_json` |
| 15 | Instalar e remover | **PASS** | **NOT RUN** | `tests/installer` e o ensaio |
| 16 | Suíte automática com resultado publicado | **NOT RUN** | **NOT RUN** | a suíte passa localmente; publicar depende da CI neste commit |

## Limitações para as notas da versão

- Experimental. Medido em aparelho só no `5597d76`, em 21/10/2026, antes da fila, do mesh, do agendador e da IA
  ([COMPATIBILITY.md](../reference/COMPATIBILITY.md)).
- Mesh testado só com dois nós na mesma máquina, em duas redes virtuais ou dois contêineres Termux. Sem processo em segundo plano: quem reenvia é o `ryx node sync`.
- Serviços e bot rodam com as permissões do Termux, sem isolamento, e o Android pode fechar tudo: não há garantia de 24 horas.
- O bot foi testado só com um servidor falso da API do Telegram.
- Tarefas remotas só de leitura (`checksum` e `validate-config`).
- Instalar precisa de internet, porque o `pip` baixa o `setuptools`.
- O pacote não é assinado.
- `kill -9` durante a instalação deixa uma pasta `ryx-pip.*` na pasta temporária; pode apagar.
- Voltar a uma versão antiga funciona para o programa; a leitura do estado gravado por uma versão mais nova não é garantida.
