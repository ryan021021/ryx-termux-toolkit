# Modelo de ameaças

Versão 0 (Fase 0, 20/10/2026). Cobre o ryx standalone que existe hoje e as fronteiras do mesh proposto
([KRAKEN MESH](specs/KRAKEN_MESH.md)), que **não existe ainda**. Nada de mesh roda em aparelho real antes desta
página ter as linhas do mesh com controle e teste.

Coluna "Teste": arquivo que prova o controle, `falta` (controle sem prova) ou `—` (controle não existe).

## Ativos

Arquivos de shell do usuário (`.bashrc`, `.zshrc`) · estado e config do ryx (`RYX_HOME`) · backups · chaves de
API em variáveis de ambiente · (mesh) chave de identidade do nó e lista de pares · bateria, dados móveis e uso
do celular pessoal.

## Fronteiras de confiança

| # | Fronteira | Confiável de um lado | Não confiável do outro |
|---|---|---|---|
| B1 | CLI | operador humano no terminal | argumentos, variáveis de ambiente |
| B2 | Sistema de arquivos | árvore do `RYX_HOME` | `$HOME`, symlinks, arquivos de backup recebidos |
| B3 | Processos | o ryx | ferramentas externas (`pkg`, `sv`, CLIs de IA) e suas saídas |
| B4 | Config | esquema validado | `config/*.toml` editado à mão, `state.json` corrompido |
| B5 | Rede (mesh, futuro) | nó pareado com chave conferida | qualquer outro na mesma rede, inclusive no mesmo Wi-Fi |
| B6 | IA (futuro) | política do ryx | saída de modelo, prompt de repositório, plugin |

## Ameaças do que existe hoje

| # | Ameaça | Fronteira | Controle | Teste |
|---|---|---|---|---|
| T1 | Backup hostil escreve fora do destino (`../`, absoluto, symlink, hardlink) | B2 | `safe_relative`, `inside`, recusa de link na restauração | `tests/security/test_hostile_backup.py` |
| T2 | Injeção pela CLI (argumento vira comando) | B1, B3 | subprocess só com lista, sem `shell=True` | `tests/security/test_cli_injection.py`, `test_static_scan.py` |
| T3 | Chave de API vazando em log ou saída | B1, B3 | `logger` mascara, `ai check` nunca mostra a chave | `tests/unit/test_logger.py`, `test_ai.py` |
| T4 | Bloco do shell estraga o `.bashrc` ou age num symlink | B2 | bloco gerenciado com backup e remoção byte a byte; **rc que é link é seguido de propósito** (`shell.py:148`, dotfiles): grava no alvo com backup do conteúdo. **Lacuna aberta:** alvo fora do `$HOME` não é recusado | `tests/unit/test_shell.py::test_rc_symlink_grava_no_alvo_e_faz_backup_do_conteudo` (prova que segue o link; não há teste de recusa) |
| T5 | Simulação que grava (`--apply` ausente e algo muda) | B1 | `decide()` | `tests/integration/test_cli.py` (falta prova por varredura do disco antes/depois) |
| T6 | `state.json` ou config corrompidos derrubam ou enganam o ryx | B4 | validação de tipos e erro claro | `tests/unit/test_state.py`, `test_config.py` |
| T7 | Corrida entre conferir e restaurar (TOCTOU) | B2 | backup aberto uma vez só, gravado contra o manifesto já conferido e com o hash refeito; pastas do destino percorridas com `dir_fd` sem seguir link; sem `--overwrite`, arquivo que aparece no meio não é apagado. No Windows não há `dir_fd`: resta uma janela curta para trocar uma pasta por link | `test_hostile_backup.py::CorridaTest` |
| T8 | Manifesto de backup gigante esgota memória | B2 | tetos: manifesto de 16 MiB, 50 mil arquivos, 32 MiB de cabeçalho seguido, 4 KiB do `.sha256`; restauração confere o espaço livre antes. Sem teto de tempo: um `.tar.gz` que expande muito ainda gasta processador na verificação | `test_hostile_backup.py::TamanhoTest` |
| T9 | Ferramenta externa trava | B3 | `timeout=` obrigatório (checado por AST) | `tests/security/test_static_scan.py::SubprocessTimeoutTest` (desde 90ba62e); mutante que tira o `timeout` do `run_text` reprova (21/10) |

## Ameaças do mesh

| # | Ameaça | Fronteira | Controle exigido | Teste |
|---|---|---|---|---|
| M1 | Aparelho estranho se pareia sozinho | B5 | pareamento só com confirmação nos dois lados e impressão digital (ADR-0004); `ryx node pair` recusa impressão digital que não bate e o próprio nó | `tests/unit/test_mesh.py::PareamentoTest`; mutantes M1 e M11 mortos |
| M2 | Par revogado volta | B5 | revogação tira a chave; o RPC recusa par `REVOKED` mesmo com a linha devolvida à mão | `tests/integration/test_mesh_ssh.py` (sshd real) e `RpcTest`; mutante M2 morto |
| M3 | Replay de mensagem ou de aprovação | B5 | id de tarefa único, lease, aprovação presa ao hash do plano (ADR-0002); no RPC, nonce de uso único por par e janela de ±120 s | `RpcTest`, `test_mesh_ssh.py`; mutantes M3 e M4 mortos. A liberação por par guarda o hash do plano (tipo, par, chave, versão do protocolo): `test_mesh_tasks.py::PermissaoTest`; mutantes N1 a N3 e N8 mortos |
| M4 | Par pede shell livre | B5 | `restrict,command=` forçado, só RPC tipado; o comando pedido é ignorado | `test_mesh_ssh.py::test_comando_pedido_pelo_par_e_ignorado`; mutantes M7 e M10 mortos |
| M5 | Mensagem malformada derruba o nó | B5 | esquema fechado (`v`, `id`, `ts`, `type` e `body` por tipo), 64 KiB, erro de fila ou de disco vira resposta e não exceção; texto vindo do par é limpo antes de ir ao terminal | `RpcTest::test_mensagens_invalidas`, `test_mesh_tasks.py::RecebeTest`; mutantes M5, M12, N9 a N11, N13, N14, N18 e N20 mortos |
| M6 | Tarefa com efeito roda duas vezes depois de queda | B5 | tarefa com efeito não é aceita de outro nó (`Kind.read_only`); as de leitura têm chave de repetição, e o pedido vencido depois de um envio diz que pode ter rodado. `NEEDS_RECONCILIATION` continua exigido antes da primeira tarefa com efeito | `test_mesh_tasks.py`; mutantes N4, N5, N7 e N15 mortos |
| M7 | Celular pessoal usado como worker pesado | B5 | perfil `personal`, o padrão, nega tarefa pesada e recusa com bateria abaixo de 50% fora da tomada, acima de 38 °C ou sem memória (ADR-0008). Quem recebe mede a si mesmo, não confia no anúncio. Nada roda sem `ryx node grant` | `test_scheduler.py`, `test_dispatch.py` e `test_mesh_tasks.py`; mutantes N1, N6 e S1 a S6 mortos. Limites não calibrados em aparelho |
| M8 | sshd do nó com senha ou escutando em todas as interfaces | B5 | `ryx server status` e, com par autorizado, `ryx doctor` conferem a config efetiva e avisam (F7) | `tests/unit/test_server.py` (T106, `612db95`), `test_doctor_mesh.py`; no aparelho, NOT VERIFIED (A15-9) |

## Ameaças de IA (antes de qualquer adaptador)

| # | Ameaça | Controle exigido | Teste |
|---|---|---|---|
| A1 | Saída de modelo vira comando | `ryx ai propose` só aceita tipo da lista e caminho da pasta de config, mostra o comando e não executa (ADR-0009) | `tests/unit/test_providers.py` (`AcaoTest`, `CliTest`) |
| A2 | Fallback silencioso para provedor pago | o único adaptador que gasta (`claude`) nasce com teto 0, exige `--share` e tem teto por pergunta; falha não troca de adaptador; o `llama` só fala com o loopback (ADR-0009) | `tests/unit/test_providers.py` (`LlamaTest`, `ClaudeTest`, `CliTest`), `test_config.py` |
| A3 | Prompt de repositório baixado manda o agente agir | parcial: nenhum comando manda arquivo ou repositório ao modelo, e a saída cai no controle da A1; marcar conteúdo externo é exigido antes do primeiro que mandar | — |

## Fora do escopo

Atacante com root ou controle total do aparelho; apps Android maliciosos com permissões próprias; o sshd e os
serviços do projeto `celular` (só os achados que afetam o ryx entram aqui).

## Riscos aceitos (com prazo)

Nenhum. T7 e T8 foram corrigidos em 25/12/2026, com o que ainda resta escrito na linha de cada um.
