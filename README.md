<p align="center"><img src="assets/banner.svg" alt="KRAKEN MESH. MANY DEVICES. ONE SWARM. YOUR RULES." width="640"></p>

<p align="center">
  <a href="https://github.com/ryan021021/ryx-termux-toolkit/actions/workflows/tests.yml"><img src="https://github.com/ryan021021/ryx-termux-toolkit/actions/workflows/tests.yml/badge.svg" alt="Testes"></a>
  <a href="https://github.com/ryan021021/ryx-termux-toolkit/actions/workflows/security.yml"><img src="https://github.com/ryan021021/ryx-termux-toolkit/actions/workflows/security.yml/badge.svg" alt="Segurança"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licen%C3%A7a-MIT-087F5B" alt="Licença MIT"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-164D42" alt="Python 3.11 ou mais novo">
</p>

# KRAKEN MESH

Transforma um celular Android num servidor seu: hospeda programas, agentes e bots de IA, religa o que cair e se junta a outros
celulares, sem root e sem alugar VPS. Tudo se controla por um painel, no próprio celular ou do computador.

O pacote e o comando se chamam `ryx`. Roda no [Termux](https://termux.dev), só com a biblioteca padrão do Python.

> **Experimental (v0.1.0), ainda sem versão lançada.** Provado num Galaxy A15 com Android 16; em outros celulares, ainda não. O que
> passou, o que falhou e o que não foi testado está em [Compatibilidade](docs/reference/COMPATIBILITY.md).

## O que faz

| | |
|---|---|
| **Servidor** | cada programa vira serviço que volta sozinho, com memória, registro e backup à vista |
| **Loja** | as fontes assinadas do Termux inteiras, e programas de npm e PyPI com versão fixa, já postos no ar |
| **IA** | entra direto na conta de vários serviços, conversa, agentes com hora marcada e bots no Telegram |
| **Rede** | junta celulares por um código e um sim; cada um só faz no outro o que você deixou |
| **Computador** | lê um QR code e abre o painel do celular numa janela, por túnel cifrado |
| **Arquivos e Git** | envia, edita e baixa arquivos; acha um projeto no GitHub e põe no ar |

## Começar

**No celular, com o app.** Ele instala o que falta e abre o painel, sem comando. Ainda não há versão pública: monte o seu, como
explica a [Instalação](docs/guides/INSTALLATION.md).

**No celular, pelo Termux:**

```sh
pkg install python git
git clone https://github.com/ryan021021/ryx-termux-toolkit && cd ryx-termux-toolkit
sh install.sh --dry-run     # mostra o que faria
sh install.sh               # mostra, pergunta e instala
ryx app install --apply --yes && ryx app open --browser
```

**No computador**, para controlar o celular (Windows ou Linux, com Python 3.11+ e o cliente `ssh`):

```sh
python scripts/montar_pc.py   # cria dist/Instalar-Kraken.exe (Windows) e dist/kraken-pc.zip (sem instalar, e Linux)
```

Toque em **Conectar um celular**, leia o QR code pelo Kraken do celular (Rede, Conectar um computador) e aceite na tela dele. O
computador não abre porta nem roda servidor.

## Segurança

- **Nada grava sem pedido.** Todo comando que escreve é simulação; só `--apply` grava, e o que é sensível exige também `--yes`.
- **O painel só escuta em `127.0.0.1`.** De fora, só por SSH, com chave fixada e a permissão dada na tela do celular.
- **Quem entra na rede não pode nada** até você liberar, aparelho por aparelho. Tirar vale na hora, até com o painel aberto.
- **Zero dependências** em tempo de execução, sem telemetria, sem `shell=True`, `eval` ou `exec`.
- **Honesto.** Celular não é data center: o Android pode encerrar o Termux. Programa da loja não fica isolado, e lê o que o Termux lê.

Achou uma falha? Siga a [Política de segurança](SECURITY.md); não abra issue pública. Os riscos e as defesas estão no
[Modelo de ameaças](docs/security/THREAT_MODEL.md).

## Documentos

| Para usar | Para entender | Para contribuir |
|---|---|---|
| [Instalação](docs/guides/INSTALLATION.md) | [Arquitetura](docs/architecture/SYSTEM_OVERVIEW.md) | [Como contribuir](CONTRIBUTING.md) |
| [Comandos](docs/reference/COMMANDS.md) | [Decisões (ADRs)](docs/adr/README.md) | [Desenvolvimento](docs/engineering/DEVELOPMENT.md) |
| [Agentes e bots](docs/guides/AGENTES.md) | [Módulos](docs/architecture/MODULES.md) | [Definição de pronto](docs/engineering/ENGINEERING_CHARTER.md) |
| [Problemas comuns](docs/guides/TROUBLESHOOTING.md) | [Compatibilidade](docs/reference/COMPATIBILITY.md) | [Mudanças](CHANGELOG.md) |

## Desenvolvimento

```sh
python scripts/suite.py          # toda a suíte, em paralelo
python scripts/prova.py          # milhares de casos sorteados, com falha provocada
python -m ruff check . && python -m ruff format --check .
```

`src/ryx/` tem o programa; `android/`, o app; `tests/`, os testes por tipo; `docs/`, os documentos. Licença [MIT](LICENSE).
