# Changelog

Formato: [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/). Versões: [SemVer](https://semver.org/lang/pt-BR/).

## [Unreleased]

### Segurança
- Chave ou token com cor de terminal encostada saía sem máscara no registro e no painel. Agora sai mascarada.

### Mudado
- Código dividido por assunto: nenhum arquivo Python passa de 600 linhas, nenhum grupo depende de outro acima dele, e
  `docs/engineering/EXTENDING.md` diz onde entra cada coisa nova. Três testes reprovam quem voltar atrás. Nada muda no uso.
- Repositório reorganizado: código, testes e documentos em pastas por assunto, apps em `apps/` e regras cobradas por teste. Os
  comandos são os mesmos; o que mudou de lugar está em `docs/engineering/STRUCTURAL_MIGRATION_LOG.md`.
- Painel refeito do zero, com 15 seções, no navegador (`ryx panel`) e em tela cheia no Termux (`ryx panel --terminal`).
  Ações, conversa, processos ao vivo e o Kraken no fundo, que dá para trocar. O que grava continua com simulação e confirmação.
- Por dentro: a vitrine da loja saiu para `catalogue.py`, e a página da loja e a da rede, para arquivos próprios. Nada muda no uso.
- O bot do Telegram pode responder com uma IA (`ryx bot brain`). Vem desligado; a resposta é só texto e nunca vira comando.

### Adicionado
- App Android (`android/`, ADR-0029): instala o que falta, prepara o Termux e abre o painel, sem comando. Provado no Galaxy A15 com o Termux já instalado.
  Um app mais novo atualiza o servidor e volta para a versão anterior se a nova não subir (ainda não provado no aparelho).
- Login direto no Kilo e na Pollinations, com renovação sozinha, e um toque no app para entrar no Claude Code, Codex e outros.
- No celular, as janelas do painel ocupam a tela inteira, com os botões presos embaixo; endereço comprido não alarga mais a página.
- Loja (`ryx store`): vitrine de apps do Termux e busca nos demais pacotes, com o plano do apt antes de instalar.
- Loja: um toque instala e põe no ar, o peso inclui as dependências, desinstalar tira do ar antes, e os dados de cada app têm
  cópia e volta (`store copy`, `copies`, `restore`, ADR-0030). Entram SFTPGo, Shiori e outros oito.
- Loja aberta ao npm e ao PyPI, só com versão fixa já aberta num celular e sem script de instalação (ADR-0031): OpenClaw, Node-RED,
  Qwen Code, Gemini CLI, Radicale, TiddlyWiki e gallery-dl. Atualização que não abre volta sozinha, com os dados.
- Vitrine com destaques e prateleiras que rolam de lado.
- Loja: conjunto pronto sobe inteiro com um toque (`store kit CONJUNTO --serve`). Entram A sua nuvem e Código em casa.
- Loja com as fontes assinadas do Termux inteiras, por assunto: a principal, e a gráfica, a da comunidade (TUR) e a de root, que se
  ligam com um toque (ADR-0032).
- Rede: juntar outro celular pelo app, sem comando: um mostra o código, o outro digita, a pessoa aprova (ADR-0033). Permissões viram
  sim ou não no cartão de cada aparelho, tirar da rede vale nos dois lados, e a troca de endereço do Wi-Fi é avisada sozinha.
- Computador (`ryx remote`, ADR-0034): janela que conecta por QR code e abre o painel do celular por túnel SSH, sem servidor no PC. Permissão
  dada e tirada na tela do celular, e os outros celulares da rede vêm junto se cada um deixar. `scripts/montar_pc.py` monta
  o zip e o instalador do Windows, com ícone, sem administrador e com desinstalação.
- Repositório: README refeito, política de segurança ampliada e Dependabot para as ações da CI.
- Servidor: memória e processador de cada serviço na tela, e o aviso de memória baixa diz quem mais usa.
- Agentes (`ryx agents`): IAs que rodam no aparelho na hora marcada, com teto por dia, sem computador ligado.
- Git pelo painel (`ryx projects search`, `get`, `pull`, `serve`, `drop`): achar no GitHub, baixar sem rodar nada e pôr no ar.
- Grok (`ryx ai grok-set`): chave própria da xAI, com teto diário. Testado só com servidor falso.
- App no celular (`ryx app`): o painel sempre no ar, com ícone na tela inicial. No ar no Galaxy A15.
- As duas linhas do ryx viraram uma. Da antiga vieram o adaptador `colab`, `ryx ai chat`, a ligação com o OpenCode,
  `ryx node diag`, o validador de apps (ADR-0007, sem comando ainda) e `scripts/suite.py`, que roda os testes em paralelo.
  O que ficou de fora e como trocar o aparelho: [guia](docs/guides/TROCA_DE_LINHA.md).
- `scripts/testar-mesh-em-casa.py` e [guia](docs/guides/TESTE_EM_CASA.md): passos 5 a 12 do MVP entre dois aparelhos de verdade no
  mesmo Wi-Fi, com um cartão para trocar as chaves e um `sshd` temporário. Em aparelho, ainda NOT RUN.
- [Auditoria dos prompts](docs/reviews/2026-12-23-prompts.md) do `CLAUDE.md`, com o que foi aplicado e o que segue sem decisão.

### Corrigido
- Loja: app cuja porta já é de outro programa vai para uma livre; Transmission, Mosquitto e Tor, que trazem serviço próprio, sobem;
  e app que ignora o pedido de parar, como o Grafana, é encerrado e desinstala. Achado abrindo os 22 no Galaxy A15.
- Publicar projeto Python no Termux: o Python de lá vem sem o pip embutido, e criar o ambiente falhava. Agora usa o do sistema.
- O ícone do painel, criado pelo Chrome, abria a página de volta do login de outros programas, e o Codex mostrava erro mesmo ligado.
- O painel abria com "Sessão inválida" no Chrome do Android quando chamado pelo Termux ou pelo ícone. Visto no Galaxy A15.
- O painel oferecia o endereço da operadora como se fosse da rede de casa; agora pede para ligar o Wi-Fi.
- `scripts/mutar.py` confundia dois mutantes gravados no mesmo segundo.
- `ryx doctor` e `ryx server status` não travam mais quando um `Include` do sshd aponta para um FIFO.
- `ryx node pair` rodado com `PYTHONPATH=src`, como o README ensina, era recusado: caminho relativo em `PYTHONPATH` e
  `RYX_HOME` agora vai absoluto para o `authorized_keys`.

## [0.1.0]

### Adicionado
- Bot do Telegram (ADR-0015): `ryx bot` mostra o estado do aparelho, os serviços, o registro e as tarefas, e liga, para ou
  religa serviço com confirmação, e avisa quando um serviço cai ou volta. Só responde ao dono. Testado com servidor falso; Telegram real e aparelho, não.
- `docs/guides/AGENTES.md`: como deixar bots e agentes seus morando no celular.
- O celular como servidor (ADR-0014): `ryx server` cadastra, liga, para, religa e remove serviços seus, mostra o registro,
  deixa o SSH só com chave e pode ligar tudo junto com o aparelho. Testado no Termux oficial em contêiner; em aparelho, não.
- Painel refeito em volta do servidor: estado, consumo, serviços com botões que funcionam e registro de cada um. No celular o
  menu fica embaixo. O mesh virou uma página opcional.
- `scripts/testar-servidor.py`: serviços do ryx com o runit de verdade, num supervisor à parte. Entra no teste do aparelho.
- `scripts/testar-mesh-termux.sh`: dois Termux oficiais em contêineres trocando tarefa, passos 5 a 12 do MVP.
- `scripts/testar-no-aparelho.sh`: teste completo dentro do Termux do aparelho, com o mesmo comando antes e depois de
  fechar o Termux.
- `scripts/testar-termux.sh`: a suíte inteira na imagem oficial do Termux, com um comando. Não substitui o aparelho.
- `install.sh` mostra o plano e pergunta antes de mudar qualquer coisa; `--yes` dispensa a pergunta e, sem terminal na
  entrada, ele avisa e segue. **Script que chama o `install.sh` num terminal precisa de `--yes`.** O manifesto guarda a
  versão e o commit de origem, e a atualização diz para onde voltar.
- `uninstall.sh --purge --dry-run` lista cada arquivo; `verify-install.sh` acusa pacote e recursos de versões diferentes.
- Marca KRAKEN MESH só de texto (ADR-0013): faixa e logo novos, `assets/tokens.json`, `assets/manifest.json` e
  `scripts/validate-assets.py`. A imagem do terminal agora é a saída real de `ryx ai status`; a anterior era inventada.
- Painel: páginas Políticas e Compatibilidade na aba Sistema, e aviso na aba Mesh de liberação de par que deixou de valer.
  Só leitura.
- Passos 5 a 12 do MVP testados entre duas redes virtuais do Linux (`tests/integration/test_mvp_lan.py`, precisa de root).
- Painel local (ADR-0012, v2.1 fase 7, só no Linux por enquanto): `ryx panel` abre uma página em `127.0.0.1` enquanto o
  comando estiver aberto, com saúde do nó, tarefas e histórico, pares e presença, fila de saída, capacidades, adaptadores de
  IA e o fim do log. O que não foi medido aparece como "desconhecido", e abrir não chama par nem modelo. A única ação é
  cancelar tarefa na fila, com simulação e confirmação, pela mesma função da CLI. A página tem cinco abas, com avisos e
  mapa dos pares na primeira e filtro de tarefas por estado. O `verify-install.sh` confere os arquivos.
- Confiabilidade (ADR-0011, v2.1 fase 6, no Linux): testes de falha com processos reais em
  `tests/integration/test_failures.py`.
- `scripts/build-release.py`: pacote de código reproduzível a partir de um commit, com `SHA256SUMS`; `--check` recusa
  cópia adulterada. O pacote não é assinado.
- `docs/engineering/RELEASE_CHECKLIST.md`: o que está provado e o que falta para lançar.
- `verify-install.sh` avisa quando a última instalação foi interrompida.
- Termux (ADR-0010, v2.1 fase 5, só no Linux por enquanto): `ryx automation boot` grava, mostra e remove um script opcional
  do Termux:Boot; aparelho de até 2 GB fica sem tarefa pesada e com uma tarefa por vez; o `doctor` avisa do sinal 9 do
  Android 12+, de pouca memória e de pasta do ryx no armazenamento compartilhado; o `info` mostra a API do Android e a
  versão do Termux. O `uninstall.sh` tira o script de boot.
- Adaptadores de IA (ADR-0009, v2.1 fase 4, no Linux): `ryx ai status`, `ask` e `propose`, com `rules` (sem modelo, o
  padrão), `llama` (o `llama-server` que você liga no próprio aparelho) e `claude` (o Claude Code, que gasta a sua conta:
  desligado por padrão, com teto por pergunta e `--share`). Sem troca automática e sem executar o que o modelo sugere.
  Config nova em `[ai]`: `adapter`, `llama_url`, `timeout_seconds` e `claude_max_usd`.
- Agendador (ADR-0008, v2.1 fase 3, no Linux): `ryx scheduler facts`, `explain` e `run` eliminam os nós que não podem
  (permissão, rede, perfil, memória, disco, bateria, temperatura, fila), ordenam os outros e dizem o motivo. O conteúdo só
  sai do nó com `--share`. Quem recebe a tarefa confere de novo com as próprias medidas. Perfil em `[worker] profile`,
  `personal` por padrão. Tarefa nova `validate-config`. Limite de 20 envios e prioridade na fila de saída.
- Tarefa remota no mesh: `ryx node grant` e `deny` (o dono libera um tipo de tarefa por par, com o hash do
  plano da ADR-0002), `submit`, `sync` e `outbox` (fila de saída com chave de repetição, limite e prazo de
  24 h), `check` (ping sob demanda) e presença `ONLINE`/`OFFLINE`/`UNKNOWN` em `ryx node list`. RPC novo:
  `capabilities` e `submit`. Só `checksum`, que é leitura; nada roda sem liberação.
- `ryx doctor` confere a config do `sshd` quando há par autorizado no mesh (M8).
- Mesh v1 pelo OpenSSH (ADR-0004, agora ACEITA para o Linux): `ryx node init`, `identity`, `pair`,
  `revoke`, `list`, `call` e `rpc`. Chave ed25519 própria do nó; pareamento só com a impressão digital
  conferida; uma linha `restrict,command="… node rpc --peer ID"` por par num bloco gerenciado do
  `authorized_keys`; RPC com esquema fechado, 64 KiB, nonce de uso único e janela de ±120 s; host key
  fixada no pareamento. Testado com um sshd real e dois nós na mesma máquina; não em aparelho.
- Modelo de PR com as seções do relatório da v2.1 §24 (testes falhados, bloqueados ou não rodados; limites
  conhecidos; segurança; próximo passo) e os itens condicionais do "pronto quando" da §19.
- Manifesto de instalação (v2.1 §21): `install.sh` grava `.ryx-manifest` com o SHA-256 do que copia, e
  `uninstall.sh --purge` apaga só o que ainda bate com ele; arquivo mudado depois ou trocado por link
  simbólico fica e é listado. Sem manifesto, o `--purge` não apaga nada. O `install.sh` passa a dizer
  como desfazer.
- `scripts/verificar-a15.sh antes|depois`: roda no Termux as checagens A15-6 e A15-7 da matriz de
  compatibilidade (suíte, `doctor`, orçamento e fila com reinício real) numa pasta isolada e grava
  um relatório com `RESULTADO …: PASS/FAIL`.
- `ryx tasks`: fila persistente de tarefas com máquina de estados (`CREATED` a `CANCELLED`), lease,
  recuperação após reinício e tarefa `checksum` (SHA-256 de arquivo relativo à pasta de config).
  Caminho com `..`, absoluto, barra invertida ou `:` é recusado no envio e de novo na execução.
- Orçamento de automação (`Budget`) com os sete campos da v2.1 §23, validados e aplicados em
  `ryx automation run`: `enabled`, `require_confirmation`, `cooldown_seconds` (pausa depois de cada
  execução, também depois de falha, guardada em `state.json`), `require_charging` (carga não medida
  conta como fora da tomada), `allow_cellular_data` (rotina com rede não roda sem ele, porque o tipo
  de rede não é medido), `max_attempts` e `max_runtime_seconds` (SIGALRM; no Windows o limite não é
  aplicado e a saída avisa). As rotinas embutidas não mudaram de orçamento. A fila usa limites próprios
  de cada tipo de tarefa.
- `ryx doctor` mostra `nó: <estado> (severidade: …)`; `--json` acrescenta `node_state` e `severity`.
- `docs/reference/COMPATIBILITY.md`: matriz de compatibilidade com PASS, FAIL, BLOCKED, NOT RUN e NOT VERIFIED.
- CLI `ryx` com os módulos `shell`, `diagnostics`, `packages`, `server`, `automation` e `ai`.
- Escritas são simulação (dry-run) por padrão; só `--apply` grava; operação sensível exige também `--yes`.
- Backup em `.tar.gz` com manifesto e SHA-256, verificação e restauração que recusa caminho fora do destino.
- Bloco gerenciado no `~/.bashrc`/`~/.zshrc` (instalação idempotente, remoção só do bloco, backup antes de gravar).
- `install.sh`, `uninstall.sh`, `bootstrap.sh` e scripts de verificação.
- Testes unitários, de integração, de instalador e de segurança; workflows de CI (testes, lint, segurança).

### Corrigido
- Tarefa interrompida depois do prazo volta para a fila se ainda tem tentativa, em vez de terminar como falha.
- Chave de par revogado continua lembrada mesmo se o mesmo id voltar com outra chave.
- Tarefa que morreu no meio não ocupa mais vaga depois do prazo; `ryx tasks run` avisa se a trava ficar presa, em vez de
  pular tarefa; e falta de `ssh` não conta mais como envio na fila do mesh.
- `ryx server status` podia dizer que o login por senha estava desligado com ele ligado, quando havia `Match` ou `Include`
  dentro de um arquivo incluído.
- `ryx tasks run` pulava tarefa se outro processo segurasse a trava; agora espera até 5 s.
- `ryx scheduler run` mandava a um par a tarefa que já estava na fila deste nó.
- `ryx node revoke` corta o acesso do par antes de qualquer outra coisa: ambiente ruim ou fila ocupada não impedem mais, e
  repetir `revoke` ou `deny` termina a limpeza da fila.
- Dois `ryx node pair` ou `ryx node init` ao mesmo tempo não gravam mais um por cima do outro.
- Sem `ssh` ou sem identidade, `ryx node sync` deixa os pedidos pendentes em vez de marcar tudo como falha; pedido cancelado
  por outro processo não sai mais, e resposta atrasada de um par não conclui pedido já passado a outro.
- `nonces.json` com data estragada é recusado, em vez de aceitar mensagem repetida.
- Mesh em pasta com espaço ou `%` no nome, e resposta do par sempre em UTF-8.
- Terminal fechado na hora de gravar o resultado deixava a tarefa presa em `RUNNING`.
- Aparelho com duas baterias contava como ligado na tomada; nome de provider com quebra de linha passava na validação.
- `install.sh` e `bootstrap.sh` paravam no Termux quando faltava `TMPDIR` (cron, ssh, serviço), porque o Android não tem
  `/tmp`. Agora usam `$PREFIX/tmp`.
- Backup feito com o relógio atrasado continua sendo o mais novo na ordem, e o `prune` não o apaga.
- `modules.toml`: módulo escrito fora de `[modules]` é recusado, em vez de ignorado calado.
- Backup: nome com barra invertida ou nomes que colidem não geram mais backup impossível de restaurar; o `prune` não conta
  arquivo vazio; a restauração confere choques de arquivo e pasta antes de gravar; o que ficou de fora é avisado, também em
  `automation run backup-config`; o arquivo vai ao disco antes de ganhar o nome.
- Backup hostil: membro esparso ou repetido não gasta processador sem limite.
- `state.json`: trava entre processos (`state.lock`). A pausa de uma rotina é gravada antes de rodar e não se estende se o
  relógio voltar.
- IA: prazo ou Ctrl-C encerra o `claude` e os filhos dele; o teto nunca arredonda para cima, e abaixo de 0.0001 fica
  desligado; o prazo do `llama` vale também para o cabeçalho.
- Fila: tarefa com registro estragado falha sozinha e não para as outras.
- Shell: `uninstall` devolve as linhas em branco do fim do arquivo; link em círculo é recusado.
- Ferramenta externa que responde fora do UTF-8 não derruba `ryx ai check` nem `ryx packages check`; texto de backup, config
  ou versão de ferramenta não mexe mais no terminal.
- No Termux, o `install.sh` usava `pip --user` por não reconhecer `TERMUX_VERSION`.
- Origem incompleta, pasta de dados inviável ou trocada por link param o `install.sh` antes do pip, e não depois.
- `pip` interrompido não deixa pastas temporárias, e senha em `RYX_REPO_URL` ou `RYX_PIP_ARGS` não aparece mais nas
  mensagens do ryx.
- Mesh: trava pelo kernel (processo morto com sinal 9 ou relógio que volta não param o mesh); arquivo ilegível deixa o
  pedido pendente e o par não vê caminhos deste nó; `ryx node revoke` repetido termina uma revogação cortada; `ryx node
  pair` que falha não deixa o par autorizado; `authorized_keys` fora do UTF-8 é preservado byte a byte.
- Fila: trava ocupada não joga fora o resultado; relógio que volta não prende tarefa; tipo desconhecido não para as
  outras; nome longo demais e link em círculo falham de vez; `checksum` não trava em FIFO trocado no caminho.
- Estado, filas e `authorized_keys` vão ao disco (`fsync`) antes da troca do arquivo.
- `install.sh` funciona dentro de um venv, confere que o ryx instalado abre e é da versão certa, e não reinstala mais
  módulos que já saíram do código.
- Atualizar guarda em `.ryx-bak` o arquivo que você mudou na pasta de dados, não grava através de link simbólico e apaga
  o que saiu da versão nova, se você não mudou.
- Instalação interrompida pode ser repetida ou removida com `uninstall.sh --purge --yes`.
- `uninstall.sh` também tira o bloco do `~/.zshrc`; com config inválida ou marcador quebrado, remove o resto, diz o que
  falta e sai com 1; avisa se há pares do mesh no `authorized_keys`.
- `bootstrap.sh` limpa a pasta temporária também quando o terminal é fechado.
- A fila de tarefas não para mais quando um `ryx` morre com o sinal 9: a trava agora é do kernel. Fechar o Termux ou
  mandar SIGTERM devolve a tarefa à fila na hora, com saída 129 ou 143.
- Restauração de backup (T7 e T8 do modelo de ameaças): o arquivo é aberto uma vez só e cada conteúdo é conferido de novo
  ao gravar; pasta do destino trocada por link no meio não é seguida; arquivo que aparece durante a restauração não é
  apagado sem `--overwrite`; falta de espaço é recusada antes de gravar. A leitura tem tetos de memória, e um backup
  passa a ter no máximo 50 mil arquivos e 16 MiB de manifesto; acima disso, a criação falha com o motivo.
- Testes do `doctor` alinhados ao contrato do T111 (campos aditivos; estado do nó medido também no texto).
- `uninstall.sh --purge` apaga só `templates/` e `config/` da pasta de dados; `backups/` fica.
- `bootstrap.sh` exige `RYX_COMMIT` (ou `RYX_INSECURE=1`); limpa a pasta temporária e sai com 130 em Ctrl-C.
- Backup: ordem por (carimbo, contador), nome reservado com `O_EXCL`, hash e conteúdo da mesma leitura,
  verificação final, fontes repetidas deduplicadas, `--path` inexistente é erro.
- Arquivos ilegíveis (UTF-8 inválido, JSON/TOML aninhado demais) viram erro claro em vez de traceback.
- `safe_relative` recusa `.` e `:`; a restauração recusa destinos repetidos ou aninhados antes de gravar.
- `packages`: "não achou" e "não consegui consultar" são coisas diferentes (`desconhecido`).
- `install.sh --strict` sai com 1 se o doctor reportar FALHA; scripts rodam o python com `-P`.
- Máscara de segredos cobre JSON, `--token x`, `GITHUB_TOKEN=`, URL com senha e aspas com espaço;
  log em `0600`, pasta de backups `0700`.
- `shell`: valida o estado antes de gravar o rc, recusa `rc_files` fora do HOME e segue link simbólico.

### Segurança
- Mesh, revisão independente de 26/12/2026 ([achados](docs/security/reviews/2026-12-26-mesh-seguranca.md)):
  - A resposta de um par tem teto durante a leitura e não derruba `sync` nem `scheduler`.
  - Cada par tem nome próprio no `known_hosts`: quem herda o IP de outro não responde por ele. O arquivo antigo é refeito.
  - A linha do `authorized_keys` diz qual chave entrou, e o RPC confere. **Linha de versão de desenvolvimento anterior é
    recusada: pareie de novo no nó que recebe.**
  - `ryx node pair` recusa chave que já está fora do bloco do ryx; `ryx node revoke` e `ryx doctor` avisam se ela continua lá.
  - Chave de par revogado só volta com `--accept-revoked-key`.
  - `ryx node revoke` e `deny` cancelam as tarefas do par na fila, e a liberação é relida antes de cada execução.
  - `ryx node rpc`: 10 s para a mensagem chegar e 4 conexões por par (Linux, Termux e macOS); o motivo das recusas fica em
    `state/rpc.log`, não na conexão.
  - Texto vindo de outro nó sai sem caracteres de controle em `ryx tasks` e `ryx scheduler`.
  - Registro de nonces com formato errado é recusado.
- `ryx doctor` e `ryx server`: só `PasswordAuthentication no` conta como desligado; aviso de teclado interativo com PAM.
- `ryx backup create --path PASTA` não leva a chave privada do nó; ela só entra se pedida pelo nome.

### Limitações conhecidas
- Experimental. Esta versão foi testada no Linux e no macOS; em aparelho Android, ainda não.
- Mesh testado só com dois nós na mesma máquina. Tarefas remotas só de leitura.
- Instalar precisa de internet, porque o `pip` baixa o `setuptools`. O pacote não é assinado.
