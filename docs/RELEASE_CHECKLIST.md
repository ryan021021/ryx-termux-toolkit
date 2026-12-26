# Checklist de lançamento

**Resultado em 26/12/2026: não dá para lançar.** A saída da fase 8 é "checklist completo, limitações documentadas,
portões passando" ([v2.1 §18](specs/KRAKEN_MESH_v2.1.md)). O checklist não está completo: nada da versão atual rodou em
aparelho, e só há um aparelho. O preparo que cabe no Linux está feito.

- Commit conferido: `1b455f3`. Depois dele só mudou documentação. Os ensaios de instalar, remover e recuperar à mão são
  anteriores: `ce15256` e `1d2575a`.
- Máquina: Linux x86_64, Python 3.13.18, git 2.43.0. Onde diz "ensaio", foi uma pasta temporária com venv e `pip` de verdade.
- **PASS** só com comando rodado nesse commit. **FAIL**: rodou e achou defeito. **BLOCKED**: falta algo fora do código.
  **NOT RUN**: existe e não foi rodado. **NOT VERIFIED**: sem prova neste commit.
- Commit novo zera a tabela: rode de novo antes de lançar.

## O que falta para lançar

| Falta | De quem depende |
|---|---|
| Rodar a versão atual no A15 (`sh scripts/verificar-a15.sh antes`, fechar o Termux, `depois`) | mantenedor, com o aparelho |
| Segundo aparelho para os passos 5 a 12 do MVP; sem ele, não lançar como runtime distribuído (§26) | mantenedor |
| CI verde no commit que vai sair, com os três jobs do macOS | push e execução da CI |
| Ligar o relato privado de vulnerabilidade no GitHub (*Settings* → *Security*): o [SECURITY.md](../SECURITY.md) manda usar, e está desligado | mantenedor |
| Escolher a versão, fechar a seção do `CHANGELOG.md` e criar a tag | mantenedor |
| Decidir se o pacote será assinado, e com qual chave | mantenedor |

## Entregas da fase 8

| Entrega | Estado | Evidência | Limite |
|---|---|---|---|
| Docs de instalação | **PASS** | os comandos de [INSTALLATION.md](INSTALLATION.md) rodaram no ensaio e em `RYX_HOME` temporário | no Termux, NOT RUN |
| SECURITY | **FAIL** | `gh api repos/.../private-vulnerability-reporting` responde `{"enabled":false}` | o texto existe; o canal principal que ele indica, não |
| Modelo de ameaças | **PASS** | [THREAT_MODEL.md](THREAT_MODEL.md) cobre mesh (M1 a M12) e painel (P1 a P7) | revisão feita por agente de IA; revisão humana, NOT RUN |
| Arquitetura | **PASS** | [ARCHITECTURE.md](ARCHITECTURE.md) descreve os módulos que `ryx modules` lista | — |
| CONTRIBUTING | **PASS** | venv, `pip install -e ".[dev]"`, testes e lint, na ordem do arquivo | no ensaio, com internet |
| Licença | **PASS** | `LICENSE` MIT, igual ao `pyproject.toml`; vai no pacote | nenhuma dependência a conferir |
| CHANGELOG | **BLOCKED** | `generate-release-notes.py 0.1.0` funciona | tudo o que veio depois está em `[Unreleased]`; falta escolher a versão |
| Checagens reproduzíveis | **PASS** | seção "Portões" abaixo, com os comandos | — |
| Artefato com integridade | **PASS** | `build-release.py` com Python 3.13 e 3.11: mesmos bytes; `sha256sum -c` e `--check` recusam cópia adulterada | sem assinatura: não prova quem fez |
| Remoção testada | **PASS** | ensaio: `.bashrc` volta ao original, pacote e pasta de dados saem, config fica igual e o estado continua lá | no Termux, NOT RUN |
| Recuperação testada | **PASS** | ensaio: `kill -9` em 7 pontos da atualização, instalação sem internet, pasta de dados apagada, volta à versão anterior | no Termux, NOT RUN |

### Pacote conferido

```text
ryx-termux-toolkit-0.1.0.tar.gz
sha256:                      b8f2e9200bc84dfef599f2103f25a05418c2888289a3d85978d59ff09813c071
tar sem compressão, sha256:  cffe88d2f5dd81bc4025fb83ceead1099be82f2abcf3828df249cfcb72c61955
```

Para repetir: `python scripts/build-release.py --ref 1b455f3`. É um ensaio, não um lançamento: o commit não tem tag.

## Portões

| Portão | Comando | Estado | Resultado |
|---|---|---|---|
| Testes unitários | `python3 -m unittest discover -s tests/unit -t .` | **PASS** | 609 testes, nenhum pulado; também no Python 3.11 |
| Segurança | o mesmo com `tests/security` | **PASS** | 70 testes, nenhum pulado; também no Python 3.11 |
| Integração | o mesmo com `tests/integration` | **PASS** | 60 testes, 4 pulados |
| `llama-server` real | `tests/integration/test_llama_server.py` | **PASS** | os 4 pulados acima, rodados com `RYX_TEST_LLAMA_SERVER` e `RYX_TEST_GGUF` |
| Instaladores e pacote | o mesmo com `tests/installer` | **PASS** | 81 testes, nenhum pulado; `pip` falso |
| Perfil simulado do A15 | o mesmo com `tests/compatibility` | **PASS** | 5 testes; não vale como aparelho |
| Lint | `ruff check .`, `ruff format --check .`, `ruff check --select S src` | **PASS** | sem achados |
| Scripts de shell | `shellcheck -s sh install.sh uninstall.sh bootstrap.sh scripts/*.sh` | **PASS** | sem achados |
| CI neste commit | `tests`, `lint` e `security` | **NOT RUN** | sem resultado quando esta página foi escrita |
| `pip install --user` fora de venv | job "Instalação isolada" da CI | **NOT RUN** | localmente o `pip` só rodou dentro de venv |
| macOS neste commit | CI | **NOT RUN** | no `4ae9659` os três passaram; no `2b7197f` dois não acharam máquina e foram cancelados |

## MVP em 16 passos (§26)

"Linux" é uma máquina só; nos passos do mesh, dois nós nela, falando por um `sshd` real em 127.0.0.1. Isso **não**
conta como aparelho real.

| # | Passo | Linux | Aparelho | Evidência no Linux |
|---|---|---|---|---|
| 1 | Instalar sem VPS | **PASS** | **NOT RUN** | ensaio a partir do pacote; `verify-install.sh` saiu com 0 |
| 2 | Diagnóstico e capacidades | **PASS** | **NOT RUN** | `ryx doctor` e `ryx scheduler facts`; o que não foi medido aparece como `não medido` |
| 3 | Tarefa local limitada | **PASS** | **NOT RUN** | ensaio: `ryx tasks submit checksum` e `run`, `SUCCEEDED` |
| 4 | Reiniciar e recuperar o histórico | **PASS** | **NOT RUN** | `test_envio_fica_na_fila_e_sobrevive_a_reinicio`; reinício do processo, não do sistema |
| 5 | Parear o segundo aparelho | **PASS** | **BLOCKED** | `test_ping_e_status_pelo_ssh` |
| 6 | Conferir identidade e permissões | **PASS** | **BLOCKED** | `test_impressao_digital_errada_nao_pareia`, `test_chave_de_host_diferente_nao_conecta` |
| 7 | Enviar tarefa pela LAN | **NOT RUN** | **BLOCKED** | só pela interface local: `test_tarefa_remota_pelo_ssh` |
| 8 | Receber e validar o resultado | **PASS** | **BLOCKED** | `test_tarefa_remota_pelo_ssh` |
| 9 | Desligar o worker no meio | **NOT RUN** | **BLOCKED** | testados em separado: `sshd` fora do ar antes do envio e processo morto no meio de tarefa local |
| 10 | Estado correto e retry seguro | **PASS** | **BLOCKED** | `test_sshd_fora_do_ar_guarda_o_pedido_e_entrega_depois`, `test_sinal_9_no_meio_da_tarefa_espera_o_prazo_sem_rodar_em_dobro` |
| 11 | Tarefa incompatível rejeitada | **PASS** | **BLOCKED** | `test_no_incompativel_sai_pelo_que_anunciou` |
| 12 | Par revogado não reconecta | **PASS** | **BLOCKED** | `test_revogado_nao_entra_nem_com_a_linha_de_volta` |
| 13 | Modelo externo desligado é rejeitado | **PASS** | **NOT RUN** | `test_claude_so_com_teto_e_share`, `test_teto_zero_desliga_e_nem_chama` |
| 14 | Logs sem segredo | **PASS** | **NOT RUN** | `test_arquivo_de_log_nao_leva_segredo`, `test_json_formatter_mascara_segredos_no_json` |
| 15 | Instalar e remover | **PASS** | **NOT RUN** | `tests/installer` e o ensaio |
| 16 | Suíte automática com resultado publicado | **NOT RUN** | **NOT RUN** | a suíte passa localmente; publicar depende da CI neste commit |

## Limitações para as notas da versão

- Experimental. Medido em aparelho só no `5597d76`, em 21/10/2026, antes da fila, do mesh, do agendador e da IA
  ([COMPATIBILITY.md](COMPATIBILITY.md)).
- Mesh testado só com dois nós na mesma máquina. Sem processo em segundo plano: quem reenvia é o `ryx node sync`.
- Tarefas remotas só de leitura (`checksum` e `validate-config`).
- Instalar precisa de internet, porque o `pip` baixa o `setuptools`.
- O pacote não é assinado.
- `kill -9` durante a instalação deixa uma pasta `ryx-pip.*` na pasta temporária; pode apagar.
- Voltar a uma versão antiga funciona para o programa; a leitura do estado gravado por uma versão mais nova não é garantida.
