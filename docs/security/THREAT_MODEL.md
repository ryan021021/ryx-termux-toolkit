# Modelo de ameaças

Versão 2 (31/12/2026). Cobre o ryx num aparelho só, o mesh pelo OpenSSH, contas e bots de IA, loja, projetos, arquivos e o
painel local. A suíte roda no Linux e num Galaxy A15; o mesh entre dois celulares de verdade, NOT RUN.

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
| B5 | Rede (mesh) | nó pareado com chave conferida | qualquer outro na mesma rede, inclusive no mesmo Wi-Fi |
| B6 | IA | política do ryx | saída de modelo, prompt de repositório, plugin |
| B7 | Painel local (`ryx panel`) | navegador que abriu o endereço com o token | outra página, outro app do aparelho, texto de par ou de arquivo |

## Ameaças do que existe hoje

| # | Ameaça | Fronteira | Controle | Teste |
|---|---|---|---|---|
| T1 | Backup hostil escreve fora do destino (`../`, absoluto, symlink, hardlink) | B2 | `safe_relative`, `inside`, recusa de link na restauração | `tests/security/test_hostile_backup.py` |
| T2 | Injeção pela CLI (argumento vira comando) | B1, B3 | subprocess só com lista, sem `shell=True` | `tests/security/test_cli_injection.py`, `test_static_scan.py` |
| T3 | Chave de API vazando em log ou saída | B1, B3 | `logger` mascara, `ai check` nunca mostra a chave | `tests/unit/core/test_logger.py`, `test_ai.py` |
| T4 | Bloco do shell estraga o `.bashrc` ou age num symlink | B2 | bloco gerenciado com backup e remoção byte a byte; **rc que é link é seguido de propósito** (`shell.py:148`, dotfiles): grava no alvo com backup do conteúdo. **Lacuna aberta:** alvo fora do `$HOME` não é recusado | `tests/unit/modules/test_shell.py::test_rc_symlink_grava_no_alvo_e_faz_backup_do_conteudo` (prova que segue o link; não há teste de recusa) |
| T5 | Simulação que grava (`--apply` ausente e algo muda) | B1 | `decide()` | `tests/integration/test_cli.py`; `tests/security/test_dry_run.py` compara o disco antes e depois de 18 comandos |
| T6 | `state.json` ou config corrompidos derrubam ou enganam o ryx | B4 | validação de tipos e erro claro; mudança do `state.json` com trava entre processos | `tests/unit/core/test_state.py` (com `test_mudancas_simultaneas_nao_se_perdem`), `test_config.py` |
| T7 | Corrida entre conferir e restaurar (TOCTOU) | B2 | backup aberto uma vez só, gravado contra o manifesto já conferido e com o hash refeito; pastas do destino percorridas com `dir_fd` sem seguir link; sem `--overwrite`, arquivo que aparece no meio não é apagado. No Windows não há `dir_fd`: resta uma janela curta para trocar uma pasta por link | `test_hostile_backup.py::CorridaTest` |
| T8 | Manifesto de backup gigante esgota memória | B2 | tetos: manifesto de 16 MiB, 50 mil arquivos, 32 MiB de cabeçalho seguido, 4 KiB do `.sha256`; restauração confere o espaço livre antes; membro esparso ou link é recusado sem ler, e membro repetido é lido uma vez. Sem teto de tempo: um `.tar.gz` que expande muito ainda gasta processador na verificação | `test_hostile_backup.py::TamanhoTest` |
| T9 | Ferramenta externa trava | B3 | `timeout=` obrigatório (checado por AST) | `tests/security/test_static_scan.py::SubprocessTimeoutTest` (desde 90ba62e); mutante que tira o `timeout` do `run_text` reprova (21/10) |
| T10 | Texto de backup, config ou versão de ferramenta mexe no terminal | B2, B3 | `printable` nas mensagens | `test_texto_do_manifesto_nao_mexe_no_terminal`, `test_erro_nao_leva_escape_do_arquivo_ao_terminal`, `test_versao_nao_mexe_no_terminal` |

## Ameaças do mesh

| # | Ameaça | Fronteira | Controle exigido | Teste |
|---|---|---|---|---|
| M1 | Aparelho estranho se pareia sozinho | B5 | pareamento só com confirmação nos dois lados e impressão digital (ADR-0004); `ryx node pair` recusa impressão digital que não bate e o próprio nó | `tests/unit/network/test_mesh.py::PareamentoTest`; mutantes M1 e M11 mortos |
| M2 | Par revogado volta | B5 | revogação tira a chave; o RPC recusa par `REVOKED` mesmo com a linha devolvida à mão. Revogação cortada termina ao repetir o comando; as tarefas dele na fila são canceladas e a liberação é relida antes de executar (a que já roda termina). Chave revogada exige `--accept-revoked-key`, mesmo se o id já voltou com outra chave; a linha traz a impressão digital, então a antiga não vale pela nova. Chave fora do bloco é avisada, não apagada. **Lacunas:** restaurar um `peers.json` velho devolve o par (revogue de novo); outro `AuthorizedKeysFile` não é conferido | `tests/integration/test_mesh_ssh.py` (sshd real), `RpcTest`, `test_revogacao_cortada_no_meio_termina_na_segunda_vez` e `RevogaTest`; mutantes M2 e R14 mortos |
| M3 | Replay de mensagem ou de aprovação | B5 | id de tarefa único, lease, aprovação presa ao hash do plano (ADR-0002); no RPC, nonce de uso único por par e janela de ±120 s; registro de nonces ilegível ou com formato errado recusa tudo. Restaurar um registro velho reabre a janela, mas a chave da tarefa impede a segunda execução | `RpcTest`, `test_mesh_ssh.py`; mutantes M3 e M4 mortos. A liberação por par guarda o hash do plano (tipo, par, chave, versão do protocolo): `test_mesh_tasks.py::PermissaoTest`; mutantes N1 a N3, N8 e R11 mortos |
| M4 | Par pede shell livre | B5 | `restrict,command=` forçado, só RPC tipado; o comando pedido é ignorado | `test_mesh_ssh.py::test_comando_pedido_pelo_par_e_ignorado`; mutantes M7 e M10 mortos |
| M5 | Mensagem malformada derruba o nó | B5 | esquema fechado (`v`, `id`, `ts`, `type` e `body` por tipo), 64 KiB, qualquer erro vira resposta genérica, sem caminho e sem stderr; o detalhe fica em `state/rpc.log` (0600, com teto e segredo mascarado) | `RpcTest::test_mensagens_invalidas`, `test_mesh_tasks.py::RecebeTest`; mutantes M5, M12, N9 a N11, N13, N14, N18, N20 e R12 mortos |
| M6 | Tarefa com efeito roda duas vezes depois de queda | B5 | tarefa com efeito não é aceita de outro nó (`Kind.read_only`); as de leitura têm chave de repetição, e o pedido vencido depois de um envio diz que pode ter rodado. `NEEDS_RECONCILIATION` continua exigido antes da primeira tarefa com efeito. Restaurar um `tasks.json` velho pode repetir uma tarefa de leitura | `test_mesh_tasks.py`, `test_failures.py` (sinal 9); mutantes N4, N5, N7, N15, R1 a R5, R15 e R17 mortos |
| M7 | Celular pessoal usado como worker pesado | B5 | perfil `personal`, o padrão, nega tarefa pesada e recusa com bateria abaixo de 50% fora da tomada, acima de 38 °C ou sem memória (ADR-0008). Quem recebe mede a si mesmo, não confia no anúncio. Nada roda sem `ryx node grant` | `test_scheduler.py`, `test_dispatch.py` e `test_mesh_tasks.py`; mutantes N1, N6 e S1 a S6 mortos. Limites não calibrados em aparelho |
| M8 | sshd do nó com senha ou escutando em todas as interfaces | B5 | `ryx server status` e, com par autorizado, `ryx doctor` conferem a config efetiva, inclusive bloco `Match` que religa a senha, e avisam (F7) | `tests/unit/modules/test_server.py` (T106, `612db95`), `test_doctor_mesh.py`; no aparelho, NOT VERIFIED (A15-9) |
| S1 | Painel vira porta para rodar programa qualquer | B1 | o painel só manda em serviço que já existe; cadastrar é só pela CLI. Nome e ação vêm de lista fechada, com CSRF e hash do plano que muda junto com o serviço (ADR-0014) | `test_panel_http.py::ServiceWriteTest` |
| S2 | Argumento do programa vira comando de shell | B1 | cada argumento sai com `shlex.quote`; quebra de linha é recusada; script com hash, e o ryx só apaga o que ninguém mexeu | `test_services.py::RunitTest` |
| S3 | Preparar o SSH tranca a pessoa para fora | B1 | recusa sem chave autorizada; confere com `sshd -t` e desfaz se o sshd recusar | `test_services.py::ServerCommandTest`; no aparelho, NOT RUN |
| S4 | Programa hospedado lê os arquivos do Termux ou esgota o aparelho | B1 | **sem defesa:** roda como o usuário do Termux, sem isolamento nem teto de memória. Hospede só o que você confia | — |
| S5 | Estranho manda no aparelho pelo bot do Telegram | B1 | só o dono, reconhecido por código sorteado de 96 bits em conversa particular; lista fechada de pedidos; mudança com confirmação de uso único, 2 minutos e hash do plano (ADR-0015). **Resta:** quem tomar a conta do dono no Telegram manda nos serviços cadastrados | `test_bot.py::OwnerTest`, `ChangeTest` e `PairTest` |
| S6 | Token do bot vaza por erro, log, backup ou redirecionamento | B1 | digitado sem aparecer; arquivo 0600 fora do backup do ryx; erro sem endereço, redirecionamento recusado, formato mascarado no log. **Resta:** outro programa do mesmo Termux consegue ler o arquivo | `test_bot.py::SecretTest` e `HttpTest` |
| S7 | Token do Colab vaza, ou o pedido vai para quem não devia | B1 | digitado sem aparecer; `colab.json` 0600 fora do backup; só `https`, sem redirecionamento; `--share` em cada pedido (ADR-0009). **Resta:** o token também fica no `opencode.json` (0600), e quem opera o túnel vê o pedido | `test_colab.py` |
| S8 | Resposta de modelo vira ordem no bot ou no agente | B1 | agente e bot só recebem e devolvem texto; nenhum tem ferramenta (ADR-0018) | `test_bot.py::BrainTest`, `test_agents.py` |
| S9 | Agente em laço gasta a conta ou a bateria | B1 | intervalo mínimo, teto por dia gravado antes da pergunta, um por vez; conta ilegível não libera gasto. **Resta:** o teto do bot fica na memória | `test_agents.py::RunTest`, `test_grok.py::AccountTest` |
| S10 | Chave da xAI vaza | B1 | digitada sem aparecer; `grok.json` 0600 fora do backup; erro sem o conteúdo. **Resta:** outro programa do mesmo Termux consegue ler | `test_grok.py` |
| S12 | Login direto cai em mão errada, ou um código falso liga a conta de outro | B1, B7 | PKCE com o segredo só na memória; `state` sorteado, de um uso e 10 minutos; a chave criada nasce com teto de gasto; só o provedor que oferece login a programas, os outros pelo comando oficial deles (ADR-0020) | `test_accounts.py`, `test_panel_http.py` |
| S13 | Chave de conta de IA vaza | B1 | digitada sem aparecer ou vinda do login; arquivo 0600 fora do backup; erro sem conteúdo; só `https` ou este aparelho. **Resta:** outro programa do mesmo Termux consegue ler | `test_accounts.py` |
| S14 | Convidado do bot gasta a conta ou manda no servidor | B1 | convite de um uso e um dia; teto por convidado; convidado só conversa; dono tira na hora (ADR-0023) | `test_personas.py` |
| S15 | Agente lê página que aponta para a rede de casa, ou a página manda no agente | B5, B6 | só `https` público; todo endereço do nome é conferido e a conexão usa o conferido; cada redirecionamento passa de novo; o que vem da página é dado e o agente não tem ferramenta (ADR-0022). **Resta:** a página pode enganar o texto da resposta | `test_web.py`, área `enderecos` de `scripts/prova.py` |
| S16 | Arquivos do painel abrem o resto do celular | B2, B7 | prateleiras fechadas; `..`, atalho e nome escondido recusados; envio num rascunho; apagar vai para a lixeira (ADR-0025) | `test_files.py`, área `arquivos` |
| S17 | Projeto publicado roda código ruim | B1, B3 | publicar é sensível; pasta ou endereço direto só pela CLI, e o painel só aceita repositório já baixado, da lista; baixar não roda nada e desliga os ganchos do git (ADR-0028); versão que não sobe volta à anterior; variável não aparece no painel nem entra no backup de carona (ADR-0026). **Sem defesa:** instalar e rodar executam o código do projeto como o usuário do Termux | `test_projects.py`, `test_repos.py` |
| S18 | Outro app do celular pega o pacote do ryx no caminho, troca o conteúdo ou manda o Termux rodar algo pelo app | B1, B7 | a entrega é por `127.0.0.1`, com caminho sorteado de 15 minutos e soma conferida antes de abrir; só a tela do app é aberta para fora; `kraken://` só vale de dentro da janela do painel, com toque e nome da lista fechada; o Termux é baixado com soma fixa. **Resta:** `allow-external-apps` vale para qualquer app a que a pessoa der a permissão do Termux; e um app que ocupe a porta 8765 antes do painel aparece na janela |
| S19 | A renovação de um login é repetida, vaza ou cai em outra conta | B1 | renovação de uso único, sob trava por conta e gravada junto da chave nova; resposta perdida nunca é repetida; a volta do login confere `state` e quem assina (`iss`). **Resta:** o mesmo da S13 |
| S18 | Par comanda o que não devia | B5 | liberação `servicos` à parte; só liga, para e religa o que o ryx criou; tirar a liberação vale na hora (ADR-0027) | `test_fleet.py` |
| S19 | Cartão de pareamento trocado no caminho | B5 | a conferência, lida na tela do outro aparelho, cobre todos os campos | `test_fleet.py` |
| S20 | Queda em laço ou a guarda gastam o celular | B1 | três religadas por hora por serviço, vinte avisos por hora, e desiste avisando (ADR-0024) | `test_always.py`, área `guarda` |
| S11 | Loja instala coisa ruim ou quebra o servidor | B1 | só o repositório do Termux, plano do apt antes, recusa se apagaria pacote, lista de protegidos (ADR-0017); a atualização diária nasce desligada e confere o plano de novo. **Resta:** app instalado não fica isolado | `test_store.py` |
| M9 | Par responde no lugar de outro que tinha o mesmo endereço | B5 | `HostKeyAlias` por par; `known_hosts` por esse nome | `test_mesh_ssh.py::test_dois_pares_no_mesmo_endereco…` (sshd real) |
| M10 | Par esgota ou trava o outro nó | B5 | resposta de até 64 KiB, cortada durante a leitura; 10 s para a mensagem chegar; 4 conexões por par. **Resta:** cada conexão custa um `sshd` e um Python; par lento atrasa o `sync` em até 10 s mais uma chamada; no Windows não há teto nem prazo na leitura | `ParHostilTest`, `test_conexoes_paradas_tem_teto_e_prazo_mesmo_depois_de_revogar` |
| M11 | Par escreve no terminal do dono (sequências de escape) | B5 | texto de tarefa e de resposta limpo na saída; caminho não imprimível recusado no envio | `test_fila_gravada_com_escape_continua_legivel_e_sai_limpa` |
| M12 | Chave privada do nó sai num backup | B2 | pulada dentro de pasta, com aviso; só entra se `--path` for o próprio arquivo | `test_backup.py::test_chave_privada_do_no_so_entra_pedida_pelo_nome`; mutante R18 morto |
| M13 | Estranho no mesmo Wi-Fi entra pelo convite ou troca a chave no caminho | B5 | segredo de 64 bits só na tela, HMAC nos dois cartões, uso único, 5 minutos, e a pessoa aprova pelo nome (ADR-0033). **Resta:** ele consegue atrapalhar o convite | `test_invite.py::TalkTest` |
| M14 | Par usa `leave` ou `moved` para mexer em outro, ou aponta o endereço para fora | B5 | o id vem da chave da conexão, nunca do corpo; só endereço da rede; a chave do sshd fica fixada | `test_invite.py::LeaveTest` |
| M15 | Par alcança mais do que o painel pelo túnel, ou abre porta no celular | B5 | `restrict` com `permitopen` só da porta do painel, `permitlisten` numa porta que ninguém abre sem root, e o comando forçado (ADR-0034) | `test_mesh_ssh.py::test_painel_pelo_tunel_e_so_a_porta_dele` |
| M16 | Convite ou sessão do painel usado por outro, em outra porta, ou depois de tirada a permissão | B5 | convite de 1 minuto e um uso, sessão à parte presa ao par e à porta, permissão relida em cada pedido. **Resta:** outro programa do computador que tome a porta do túnel caído | `test_panel_http.py::VisitorTest`, `test_remote.py` |
| M17 | Estranho na rede atende no lugar do celular que leu o QR | B5 | sem o segredo de 64 bits do QR a resposta não confere e é ignorada; a pessoa vê o nome dos dois lados | `test_vouch.py::ScanTest` |
| M18 | Celular invadido traz um aparelho estranho para os outros | B5 | só com a permissão `apresentar`, desligada de fábrica; tirar quem trouxe tira quem veio; quem já foi tirado não volta. **Resta:** com a permissão dada, quem invadir A abre o painel de B | `test_vouch.py::NetworkTest` |

As correções da revisão de 26/12/2026 têm ainda 36 mutantes próprios (S1 a S36), todos mortos.

## Ameaças do painel

| # | Ameaça | Fronteira | Controle | Teste |
|---|---|---|---|---|
| P1 | Outro aparelho ou app abre o painel | B7 | só `127.0.0.1`, sem opção de endereço; token de 256 bits por execução, de um acesso, comparado em tempo constante | `test_panel_http.py::SessionTest` |
| P2 | Página de fora lê ou age (CSRF, DNS rebinding, moldura) | B7 | `Host` exato, `Origin`, `Sec-Fetch-Site`, cookie `SameSite=Lax`, prova contra CSRF em POST, sem CORS, `frame-ancestors 'none'` | `SessionTest`, `WriteTest`, `HeadersTest` |
| P3 | Texto hostil de par, tarefa ou log vira script | B7 | JSON e `textContent`, CSP sem inline e com Trusted Types, controle e bidi trocados por `?` | `test_texto_hostil_sai_so_como_dado`, `test_arquivos_sem_nada_inline_nem_de_fora` |
| P4 | Painel fura a permissão da CLI | B1, B7 | só ação de lista fechada, pelo próprio `ryx`, sem shell e com o mesmo `decide`; hash do plano; módulos relidos a cada pedido | `test_panel_data.py::CancelTest` |
| P5 | Cliente lento ou corpo grande trava o painel | B7 | 10 s para o pedido inteiro, tamanho por caminho (1 KiB a 4 MiB), 16 conexões | `LimitsTest` |
| P6 | Convite ou sessão do app cai em mão errada | B7 | convite de um uso, 10 minutos, só o hash no disco; sessão em arquivo 0600; `ryx app logout` derruba todos (ADR-0019). **Resta:** celular desbloqueado no navegador que entrou | `test_panel_app.py`, `test_panel_http.py::AppTest` |
| P6 | Segredo na tela ou no log | B7 | máscara nos formatos conhecidos, conteúdo e resultado de tarefa nunca saem, pedidos não são registrados, 500 sem detalhe | `SnapshotTest`, `test_erro_interno_sem_detalhe` |
| P7 | Outro servidor em `127.0.0.1` recebe o cookie do painel | B7 | **sem controle completo**: navegador não separa cookie por porta; a sessão morre com o comando | — |

## Ameaças de IA

| # | Ameaça | Controle exigido | Teste |
|---|---|---|---|
| A1 | Saída de modelo vira comando | `ryx ai propose` só aceita tipo da lista e caminho da pasta de config, mostra o comando e não executa (ADR-0009) | `tests/unit/ai/test_providers.py` (`AcaoTest`, `CliTest`) |
| A2 | Fallback silencioso para provedor pago | o único adaptador que gasta (`claude`) nasce com teto 0, exige `--share` e tem teto por pergunta; falha não troca de adaptador; teto arredondado para baixo; prazo ou interrupção encerra o processo e os filhos (se o ryx morrer com o sinal 9, a pergunta em curso pode seguir); o `llama` só fala com o loopback (ADR-0009) | `tests/unit/ai/test_providers.py` (`LlamaTest`, `ClaudeTest`, `CliTest`), `test_config.py` |
| A3 | Prompt de repositório baixado manda o agente agir | parcial: nenhum comando manda arquivo ou repositório ao modelo, e a saída cai no controle da A1; marcar conteúdo externo é exigido antes do primeiro que mandar | — |

## Fora do escopo

Atacante com root ou controle total do aparelho; apps Android maliciosos com permissões próprias; o sshd e os
serviços do projeto `celular` (só os achados que afetam o ryx entram aqui).

## Riscos aceitos (com prazo)

T7 e T8 foram corrigidos em 25/12/2026, com o que ainda resta escrito na linha de cada um. Sem prazo, propostos em
26/12/2026 e à espera do mantenedor:

- P7: o cookie do painel é visível a outro servidor em `127.0.0.1` aberto no mesmo navegador.
- Par autorizado pode repetir `capabilities` e gastar bateria: cada pedido mede o aparelho.
- Par que mente medidas ótimas atrai tarefas enviadas com `--share`. Ele só vê o que o dono aceitou compartilhar, e o
  resultado não prova execução honesta.
