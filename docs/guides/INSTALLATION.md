# Instalação

Requisitos: Python **3.11+** com `pip`, e internet na hora de instalar (o `pip` baixa o `setuptools` para montar o
pacote). No Termux: `pkg install python git`. Sem root.

> Ainda não há versão lançada nem pacote no PyPI. Instale a partir de um clone, ou de um pacote que você mesmo gerou
> (veja [Instalar de um pacote](#instalar-de-um-pacote)).


## Pelo app, sem comando

O app Kraken instala o que falta e abre o painel. Ele ainda não tem versão pública: por enquanto, monte o seu num computador com o SDK do
Android (build-tools e uma plataforma) e o JDK 17 ou mais novo:

```bash
python scripts/montar_apk.py          # cria dist/kraken.apk, assinado com a chave de teste
adb install -r dist/kraken.apk        # ou copie o arquivo para o celular e toque nele
```

No celular, abra o app e siga a tela: Termux, permissão, config, programas e servidor. Não precisa de root. Provado só no Galaxy A15 com
Android 16 e Termux já instalado; o app aceita Android 7 ou mais novo, mas outros aparelhos ainda não foram testados (ADR-0029).

## No computador, para controlar o celular

Precisa de Python 3.11+ (com tkinter) e do cliente `ssh`, que o Windows 10 e o 11 costumam já trazer. O computador não abre porta.

```sh
python scripts/montar_pc.py     # cria dist/kraken-pc.zip e, no Windows, dist/Instalar-Kraken.exe
```

**No Windows**, abra o `Instalar-Kraken.exe`. Ele confere o Python e o `ssh`, instala só para o seu usuário, sem administrador e sem
baixar nada, e põe o ícone no menu Iniciar e na área de trabalho. Para atualizar, abra um instalador mais novo. Para tirar:
Configurações, Aplicativos instalados, Kraken Mesh. O instalador ainda não tem assinatura digital, então o Windows pode avisar que não
conhece o autor: abra só o que você montou ou recebeu de quem confia.

**Sem instalar, ou no Linux:** descompacte o zip e abra `Kraken.cmd` ou `kraken.sh`.

A chave do computador e a lista de celulares ficam em `.kraken-mesh`, na sua pasta de usuário, separadas de um `ryx` instalado.
Desinstalar não apaga essa pasta.

Depois:

1. Abra o Kraken.
2. Toque em **Conectar um celular**. No Kraken do celular: Rede, Conectar um computador. Leia o QR code ou digite o código.
3. Na tela do celular, aceite e escolha se o computador já pode abrir o painel.
4. De volta ao computador, **Abrir painel**.

Os dois precisam estar no mesmo Wi-Fi. Para tirar o acesso: no celular, Rede, e desligue a permissão ou toque em Tirar da rede.

## 1. Conferir o ambiente

```sh
sh scripts/check-environment.sh
```

Só lê. Sai com 1 se faltar Python 3.11+.

## 2. Instalar

```sh
sh install.sh --dry-run     # só mostra o plano
sh install.sh               # mostra o plano, pergunta e instala
```

O que o `install.sh` faz, nesta ordem:

1. confere Python, `pip`, a origem e a pasta de dados; se algo não serve, para antes de mudar qualquer coisa;
2. mostra o plano (sistema, versão e commit de origem, comando do `pip`, arquivos a guardar ou apagar) e pergunta. Só `s`
   ou `sim` (`y`, `yes`) seguem; recusar sai com 1 e não muda nada;
3. instala com o `pip`, a partir de uma cópia temporária do código: `--user` no computador, sem `--user` no Termux ou
   dentro de um venv. Depois confere se o `ryx` abre e se a versão é a certa. Se algo falhar, para aqui, sem tocar no resto;
4. copia `templates/` e `config/` para a pasta de dados (`~/.local/share/ryx`) e grava o manifesto
   `.ryx-manifest` ali, com o SHA-256 de cada arquivo copiado e a origem;
5. roda `python -m ryx doctor` e mostra o resultado; se o doctor reportar FALHA, a última linha diz
   `doctor reportou FALHA` (e com `--strict` o script sai com 1).

Sem terminal na entrada (CI, pipe), não há a quem perguntar: ele mostra o plano, avisa e segue. Resposta por pipe não é
lida: `echo n | sh install.sh` instala. Num script rodado em terminal, use `--yes`.

Opções: `--dry-run` (nunca grava, nem com `--yes`), `--yes`, `--no-pip` (só copia recursos; para desenvolvimento com `PYTHONPATH=src`),
`--skip-doctor`, `--strict` (sai com 1 se o doctor reportar FALHA). Variáveis: `PYTHON`, `RYX_HOME` (isola os dados
numa pasta; o pacote Python continua indo para onde o `pip` instala), `RYX_PIP_ARGS` (argumentos extras do pip).

Se o `ryx` não for encontrado depois, acrescente `~/.local/bin` ao `PATH` ou use `python -m ryx`.

## 3. Conferir depois

```sh
sh scripts/verify-install.sh
```

Só lê. Sai com 1 se faltar arquivo, se a última instalação foi interrompida, se o pacote e os
recursos copiados forem de versões diferentes ou se o `doctor` apontar falha.

## 4. Bloco do shell (opcional)

```sh
ryx shell install              # simula
ryx shell install --apply      # grava o bloco no ~/.bashrc (faz backup antes)
```

## Instalar de um repositório remoto

```sh
RYX_REPO_URL=<url-do-repo> RYX_COMMIT=<sha completo> RYX_REF=main sh bootstrap.sh --dry-run
```

O `bootstrap.sh` clona numa pasta temporária, **exige e confere o commit** (`RYX_COMMIT`) e roda o
`install.sh` repassando as opções. `RYX_COMMIT` precisa ser o commit mais novo de `RYX_REF`, que pode ser uma branch ou
uma tag. Sem `RYX_COMMIT` ele recusa; só `RYX_INSECURE=1` (valor exato) instala sem conferir, por sua conta e risco.
A pasta temporária some ao terminar, falhar, receber Ctrl-C ou fechar o terminal, então o `uninstall.sh` não fica no
aparelho: para remover depois, use o de um clone. Não existe URL padrão de propósito.

## Instalar de um pacote

O pacote é o código de um commit, com um arquivo de somas ao lado. Confira **antes** de extrair:

```sh
python scripts/build-release.py --out ../pacote     # num clone: gera o .tar.gz e o SHA256SUMS
cd ../pacote
sha256sum -c SHA256SUMS                             # no macOS: shasum -a 256 -c SHA256SUMS
tar -xzf ryx-termux-toolkit-0.1.0.tar.gz
cd ryx-termux-toolkit-0.1.0 && sh install.sh
```

Se a conferência não disser `OK`, não instale. Ela mostra que o arquivo chegou inteiro, não quem o fez: o pacote não é
assinado. Guarde a pasta extraída, porque o `uninstall.sh` está nela.

## Atualizar

Pegue o código novo e rode `sh install.sh` de novo, com as mesmas variáveis. Config, estado e backups não são tocados.
O fim da saída diz qual era a versão anterior e o commit, quando registrados, para você saber para onde voltar.

- Arquivo que você mudou na pasta de dados é guardado como `<nome>.ryx-bak` antes de ser trocado, e a saída diz qual.
- Arquivo que saiu da versão nova é apagado; se você o mudou, fica.
- Pasta de `templates/` ou `config/` que virou link simbólico: o `install.sh` para, para não gravar no alvo do link.

Para voltar à versão anterior, rode o `install.sh` dela por cima. Isso vale para o programa; o estado gravado por uma
versão mais nova pode não abrir numa antiga, então faça `ryx backup create --apply` antes de atualizar.

## Se a instalação parar no meio

Rode `sh install.sh` de novo. Cada arquivo é trocado de uma vez, então nenhum fica pela metade, e o
`verify-install.sh` avisa se a cópia foi interrompida. Se preferir desistir, `sh uninstall.sh --purge --yes` também
remove uma instalação incompleta.

## Desinstalar

```sh
sh uninstall.sh --dry-run
sh uninstall.sh                    # remove o bloco do shell, o script de boot e o pacote; mantém config, estado e backups
sh uninstall.sh --purge --dry-run  # lista cada arquivo que o --purge apagaria
sh uninstall.sh --purge --yes      # também apaga o que o install.sh copiou (backups/ fica)
```

Config, estado e backups **nunca** são apagados pelo desinstalador. Se algo não puder ser removido (config inválida,
marcador quebrado, falha do pip), ele remove o resto, diz o que falta e sai com 1.

Se você pareou outros aparelhos, revogue-os antes com `ryx node revoke ID --apply`: o `uninstall.sh` avisa, mas não mexe
no `~/.ssh/authorized_keys`.

O `--purge` segue o manifesto `.ryx-manifest` e é conservador (v2.1 §21): apaga só o arquivo que ainda tem o
SHA-256 gravado na instalação. Arquivo que você mudou depois, ou que virou link simbólico, fica, e a saída diz qual
(`mantido (mudou depois da instalação): …`); nesse caso o manifesto também fica. As cópias `.ryx-bak` são suas e também
ficam. Linha do manifesto que aponte para fora de `templates/` ou `config/` é ignorada. Sem manifesto (instalação muito
antiga), nada é apagado: rode o `install.sh` de novo para gerar o manifesto, ou apague à mão.
