# Checklist de lançamento

**Resultado em 31/12/2026: não dá para lançar.** A saída da fase 8 é "checklist completo, limitações documentadas,
portões passando" ([v2.1 §18](../archive/specs/KRAKEN_MESH_v2.1.md)). Os portões passam no Linux, mas faltam provas no aparelho neste
commit, o Telegram real e dois celulares na rede.

- Commit conferido: `aef9aaf`. O contêiner do Termux rodou no `4bf26e7`; entre os dois só muda um comentário de teste. Depois do `aef9aaf`,
  este arquivo e a matriz de compatibilidade. Os ensaios de recuperação à mão são anteriores: `ce15256` e `1d2575a`.
- Máquina: Linux x86_64, Python 3.13, git 2.43.0. Onde diz "ensaio", foi uma pasta temporária com venv e `pip` de verdade.
- **PASS** só com comando rodado nesse commit. **FAIL**: rodou e achou defeito. **BLOCKED**: falta algo fora do código.
  **NOT RUN**: existe e não foi rodado. **NOT VERIFIED**: sem prova neste commit.
- Commit novo zera a tabela: rode de novo antes de lançar.

## O que falta para lançar

| Falta | De quem depende |
|---|---|
| Rodar a versão que vai sair no A15: a suíte, `sh scripts/testar-no-aparelho.sh`, reiniciar o aparelho e ver os serviços voltarem | mantenedor, com o aparelho |
| Testar o bot com o Telegram real, no aparelho ([AGENTES.md](../guides/AGENTES.md)) | mantenedor, com o token dele |
| Dois celulares para os passos 5 a 12 do MVP, com `scripts/testar-mesh-em-casa.py` ([guia](../guides/TESTE_EM_CASA.md)); sem isso, não lançar como runtime distribuído (§26) | mantenedor |
| CI verde no commit que vai sair, com os três jobs do macOS | push e execução da CI |
| Ligar o relato privado de vulnerabilidade no GitHub (*Settings* → *Security*): o [SECURITY.md](../../SECURITY.md) manda usar, e está desligado | mantenedor |
| Se o app Android sair junto: criar a chave de publicação e guardar cópia fora do computador; sem ela não há atualização | mantenedor |
| Criar a tag `v0.1.0` e pôr a data na seção do `CHANGELOG.md`, só depois do teste no aparelho | mantenedor |
| Conferir a marca KRAKEN MESH no INPI, EUIPO e USPTO antes de divulgar ([ADR-0013](../adr/0013-marca-kraken-mesh.md)) | mantenedor |

## Entregas da fase 8

| Entrega | Estado | Evidência | Limite |
|---|---|---|---|
| Docs de instalação | **PASS** | do pacote, numa pasta vazia com venv: `install.sh --yes`, `verify-install.sh` e `ryx doctor` saíram com 0 | no Termux, só em contêiner; app e instalador do PC, na matriz |
| SECURITY | **FAIL** | `gh api repos/.../private-vulnerability-reporting` responde `{"enabled":false}` | o texto existe; o canal principal que ele indica, não |
| Modelo de ameaças | **PASS** | [THREAT_MODEL.md](../security/THREAT_MODEL.md) cobre mesh (M1 a M18), painel (P1 a P7), servidor e bot (S1 a S20) e IA (A1 a A3) | revisão feita por agente de IA; revisão humana, NOT RUN |
| Arquitetura | **NOT VERIFIED** | [SYSTEM_OVERVIEW.md](../architecture/SYSTEM_OVERVIEW.md) foi refeito com a reorganização | não conferido linha a linha contra o código |
| CONTRIBUTING | **NOT RUN** | — | o ensaio de seguir o arquivo do zero é do `d77dbac` |
| Licença | **PASS** | `LICENSE` MIT, igual ao `pyproject.toml`; vai no pacote | nenhuma dependência a conferir |
| CHANGELOG | **PASS** | versão 0.1.0 e pacote sem assinatura decididos em 26/12/2026; o que entrou depois está em `Unreleased` | falta a data, que é a da tag |
| Checagens reproduzíveis | **PASS** | seção "Portões" abaixo, com os comandos | — |
| Artefato com integridade | **PASS** | `build-release.py --check` aceita o pacote; mesmos bytes e recusa de cópia adulterada em `tests/installer` | sem assinatura: não prova quem fez |
| Remoção testada | **PASS** | ensaio: `uninstall.sh --purge --yes` devolve o `.bashrc` original, tira o pacote e os arquivos copiados, e deixa config, estado e backups; a saída avisa dos tokens | no aparelho, NOT RUN |
| Recuperação testada | **PASS** em parte | atualização cortada com `kill -9` e volta à versão anterior em `tests/installer` | sem internet e pasta apagada: ensaio à mão antigo, NOT RUN neste commit |

### Pacote conferido

```text
ryx-termux-toolkit-0.1.0.tar.gz
sha256:                      efb01c6ddd8ac1ed29f248fafa0a817a9115bdc719df21a34f7f83714754c9ed
tar sem compressão, sha256:  1b9f87676caefa6e3b20fe8b4c79cb51bcad657d1ba07afd4c51343fcf17a206
```

Para repetir: `python scripts/build-release.py --ref aef9aaf`. É um ensaio, não um lançamento: o commit não tem tag.

## Portões

| Portão | Comando | Estado | Resultado |
|---|---|---|---|
| Suíte completa | `python3 scripts/suite.py` | **PASS** | 1650 testes, 0 falhas, 6 pulados, como root e com o `llama-server`; as cinco linhas abaixo são as partes dela |
| Testes unitários | `python3 -m unittest discover -s tests/unit -t .` | **PASS** | 1331 testes |
| Segurança | o mesmo com `tests/security` | **PASS** | 126 testes |
| Integração | o mesmo com `tests/integration` | **PASS** | 73 testes; sem root e sem o `llama-server`, 11 são pulados, e a CI pula |
| `llama-server` real | `tests/integration/test_llama_server.py` | **PASS** | os 4 testes, dentro dos 73 acima, com `RYX_TEST_LLAMA_SERVER` e `RYX_TEST_GGUF` |
| Instaladores e pacote | o mesmo com `tests/installer` | **PASS** | 115 testes; os 3 do instalador do PC só rodam no Windows |
| Perfil simulado do A15 | o mesmo com `tests/compatibility` | **PASS** | 5 testes; não vale como aparelho |
| Lint | `ruff check .`, `ruff format --check .`, `ruff check --select S src` | **PASS** | sem achados |
| Scripts de shell | `shellcheck -s sh install.sh uninstall.sh bootstrap.sh scripts/*.sh` | **PASS** | sem achados |
| Arquivos da marca | `python scripts/validate-assets.py` | **PASS** | 8 arquivos, nenhum problema |
| Termux oficial em contêiner | `sh scripts/testar-termux.sh` | **PASS** | no `4bf26e7`: 1650 testes, 0 falhas, 16 pulados, e os serviços com o runit de verdade; não vale como aparelho |
| CI neste commit | `tests`, `lint` e `security` | **NOT RUN** | sem resultado quando esta página foi escrita; no `bab7915` (PR 13) os 9 jobs passaram, com os três do macOS |
| `pip install --user` fora de venv | job "Instalação isolada" da CI | **NOT RUN** | localmente o `pip` só rodou dentro de venv |
| macOS neste commit | CI | **NOT RUN** | os três jobs passaram no `bab7915` |

## MVP em 16 passos (§26)

"Linux" é uma máquina só. Os passos 5 a 12 rodam entre dois network namespaces ligados por um cabo virtual, cada nó com IP,
HOME e `sshd` próprios (`tests/integration/test_mvp_lan.py`, precisa de root; a CI pula). Isso **não** conta como aparelho
real. Abaixo, "LAN" é esse arquivo.

A coluna Aparelho vale para o commit conferido. O que já rodou no A15 em versões anteriores, inclusive em rede com um PC com Windows (sem
contar como dois celulares), está em [COMPATIBILITY.md](../reference/COMPATIBILITY.md): A15-1 a A15-25 e MESH2.

| # | Passo | Linux | Aparelho | Evidência no Linux |
|---|---|---|---|---|
| 1 | Instalar sem VPS | **PASS** | **NOT RUN** | ensaio a partir do pacote; `verify-install.sh` saiu com 0 |
| 2 | Diagnóstico e capacidades | **PASS** | **NOT RUN** | `ryx doctor` e `ryx scheduler facts`; o que não foi medido aparece como `não medido` |
| 3 | Tarefa local limitada | **PASS** | **NOT RUN** | ensaio: `ryx tasks submit checksum` e `run`, `SUCCEEDED`; caminho de fora da pasta de config, recusado |
| 4 | Reiniciar e recuperar o histórico | **PASS** | **NOT RUN** | `test_envio_fica_na_fila_e_sobrevive_a_reinicio`; reinício do processo, não do sistema |
| 5 | Parear o segundo aparelho | **PASS** | **BLOCKED** | `test_ping_e_status_pelo_ssh`; LAN: `test_passos_5_a_8_parear_conferir_enviar_e_receber` |
| 6 | Conferir identidade e permissões | **PASS** | **BLOCKED** | `test_impressao_digital_errada_nao_pareia`, `test_chave_de_host_diferente_nao_conecta`; LAN: o mesmo do passo 5 |
| 7 | Enviar tarefa pela LAN | **PASS** | **BLOCKED** | LAN: o mesmo do passo 5; rede virtual, não Wi-Fi |
| 8 | Receber e validar o resultado | **PASS** | **BLOCKED** | `test_tarefa_remota_pelo_ssh`; LAN: o mesmo do passo 5 |
| 9 | Desligar o worker no meio | **PASS** | **BLOCKED** | LAN: `test_passos_9_e_10_worker_morto_no_meio_da_tarefa` e `test_passos_9_e_10_cabo_solto_no_meio_da_tarefa`; sinal 9 e link derrubado, não corte de energia |
| 10 | Estado correto e retry seguro | **PASS** | **BLOCKED** | `test_sshd_fora_do_ar_guarda_o_pedido_e_entrega_depois`, `test_sinal_9_no_meio_da_tarefa_espera_o_prazo_sem_rodar_em_dobro`; LAN: os dois do passo 9 |
| 11 | Tarefa incompatível rejeitada | **PASS** | **BLOCKED** | `test_no_incompativel_sai_pelo_que_anunciou`; LAN: `test_passo_11_tarefa_incompativel_e_rejeitada`, com exigência posta pelo teste |
| 12 | Par revogado não reconecta | **PASS** | **BLOCKED** | `test_revogado_nao_entra_nem_com_a_linha_de_volta`; LAN: `test_passo_12_par_revogado_nao_reconecta`, com o par fora do ar na hora da revogação |
| 13 | Modelo externo desligado é rejeitado | **PASS** | **NOT RUN** | `test_claude_so_com_teto_e_share`, `test_teto_zero_desliga_e_nem_chama` |
| 14 | Logs sem segredo | **PASS** | **NOT RUN** | `test_arquivo_de_log_nao_leva_segredo`, `test_json_formatter_mascara_segredos_no_json` |
| 15 | Instalar e remover | **PASS** | **NOT RUN** | `tests/installer` e o ensaio |
| 16 | Suíte automática com resultado publicado | **NOT RUN** | **NOT RUN** | a suíte passa localmente; publicar depende da CI neste commit |

## Limitações para as notas da versão

- Experimental. Medido num só modelo de celular, o Galaxy A15 com Android 16, em commits de 31/12/2026 anteriores ao que vai sair
  ([COMPATIBILITY.md](../reference/COMPATIBILITY.md)). Outros aparelhos, outras versões do Android e celular sem Termux: NOT RUN.
- Mesh testado entre o A15 e um PC, e com dois nós na mesma máquina; entre dois celulares, NOT RUN. Quem reenvia o que ficou pendente é o
  `ryx node sync`.
- Serviços e bot rodam com as permissões do Termux, sem isolamento, e o Android pode fechar tudo: não há garantia de 24 horas.
- O bot foi testado só com um servidor falso da API do Telegram.
- Tarefas remotas só de leitura (`checksum` e `validate-config`).
- Instalar precisa de internet, porque o `pip` baixa o `setuptools`.
- O pacote não é assinado.
- `kill -9` durante a instalação deixa uma pasta `ryx-pip.*` na pasta temporária; pode apagar.
- Voltar a uma versão antiga funciona para o programa; a leitura do estado gravado por uma versão mais nova não é garantida.
