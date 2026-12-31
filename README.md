<p align="center"><img src="assets/banner.svg" alt="KRAKEN MESH. MANY DEVICES. ONE SWARM. YOUR RULES." width="640"></p>

# ryx-termux-toolkit

KRAKEN MESH é o nome do produto; o pacote e o comando continuam `ryx`.

Toolkit modular de linha de comando para o **Termux** (Android): diagnóstico do ambiente, bloco gerenciado no
`.bashrc`/`.zshrc`, pacotes recomendados, rotinas de backup e detecção de CLIs de IA. Transforma um celular Android
em servidor: hospeda programas seus, religa o que cair e aceita SSH só com chave, sem root. O mesh entre aparelhos é opcional.

> **Status: experimental (v0.1.0), sem versão lançada.** Os testes automatizados passam no Linux e no macOS. Em
> aparelho real só uma versão antiga foi testada; a atual, **ainda não**. Leia [Limitações](#limitações) antes de
> confiar nele. O que falta para lançar está em [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md).

## Por que existe

- **Nada grava sem você pedir.** Todo comando que escreve é simulação por padrão; só `--apply` grava, e ação
  sensível exige também `--yes`.
- **Só biblioteca padrão do Python (3.11+).** Zero dependências em tempo de execução, nada de rede ao importar.
  Instalar usa a internet: o `pip` baixa o `setuptools` para montar o pacote.
- **Reversível.** O bloco do shell é idempotente, tem backup antes de gravar e a remoção devolve o arquivo
  byte a byte. Backups têm manifesto e SHA-256, e a restauração recusa caminho fora do destino.
- **Honesto.** Cada módulo declara sua estabilidade; hoje todos são `experimental`.

## Instalação rápida

Num clone do repositório (veja [docs/INSTALLATION.md](docs/INSTALLATION.md) para todas as opções):

```sh
sh scripts/check-environment.sh      # só confere o ambiente
sh install.sh --dry-run              # mostra o que faria
sh install.sh                        # instala com o pip, para o seu usuário, e roda o doctor
```

Sem instalar nada, direto da árvore do código: `PYTHONPATH=src python -m ryx doctor`.

## Uso

```sh
ryx doctor                      # diagnóstico (ok / aviso / falha), --json para scripts
ryx info                        # versão, plataforma e pastas
ryx modules                     # módulos ligados e sua estabilidade

ryx shell install               # simula; com --apply grava o bloco no ~/.bashrc
ryx shell uninstall --apply     # remove só o bloco do ryx
ryx packages check              # o que falta dos pacotes recomendados
ryx server status               # sshd, serviços e wake-lock (no Termux)
ryx server setup                # simula: SSH só com chave e sshd sempre de pé
ryx server list                 # seus serviços: no ar, parado ou caindo
ryx bot setup                   # simula: bot do Telegram que só responde a você
ryx panel                       # painel no navegador do próprio aparelho
ryx backup create --apply       # backup da config e dos agentes
ryx backup verify <arquivo>     # confere manifesto e SHA-256
ryx automation list             # rotinas fechadas: doctor, backup-config, prune-backups
ryx ai check                    # quais CLIs de IA existem e se há chave (nunca mostra a chave)
ryx ai status                   # adaptadores de IA e o estado de cada um
```

Referência completa: [docs/COMMANDS.md](docs/COMMANDS.md). Bots e agentes no celular: [docs/AGENTES.md](docs/AGENTES.md).

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `src/ryx/` | pacote: núcleo, fila de tarefas, mesh, agendador, adaptadores de IA e `modules/` |
| `templates/` | trechos de shell (bash/zsh) e temas |
| `config/` | `default.toml` (valores) e `modules.toml` (liga/desliga módulos) |
| `scripts/` | verificações, pacote de lançamento e notas de versão |
| `tests/` | `unit`, `integration`, `installer`, `security` e `compatibility` |
| `docs/` | arquitetura, comandos, módulos, segurança e solução de problemas |

## Limitações

- A CI roda a suíte no Ubuntu e no macOS. Em aparelho real só houve algumas checagens; o que passou e o que falta
  está em [docs/COMPATIBILITY.md](docs/COMPATIBILITY.md).
- O painel só abre neste aparelho (`127.0.0.1`). Pelo painel dá para baixar do Git e pôr no ar o que foi baixado; cadastrar programa livre e parear continuam só no terminal.
- App da loja não fica isolado: ele lê o mesmo que o Termux lê.
- Celular não é servidor de data center: o Android pode encerrar o Termux, e não há garantia de 24 horas no ar.
- Sem sistema de plugins e sem agendamento por horário (o `ryx automation crontab` só
  *sugere* linhas). O `ryx scheduler` escolhe em que nó rodar, não quando.
- `packages install` só funciona no Termux e depende do `pkg`.
- Detalhes por módulo em [docs/MODULES.md](docs/MODULES.md).

## Desenvolvimento

```sh
python scripts/suite.py                       # toda a suíte, em paralelo
python -m unittest discover -s tests -t .     # a mesma, em sequência
python scripts/prova.py                       # milhares de casos sorteados, com falha provocada
python -m ruff check . && python -m ruff format --check .
```

Regras de engenharia e definição de pronto: [docs/ENGINEERING_CHARTER.md](docs/ENGINEERING_CHARTER.md).
Veja também [CONTRIBUTING.md](CONTRIBUTING.md) e [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).
Segurança: [SECURITY.md](SECURITY.md). Licença: [MIT](LICENSE).
