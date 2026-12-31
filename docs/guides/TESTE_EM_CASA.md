# Teste em casa, com aparelho de verdade

Duas partes. A primeira só precisa do celular; a segunda, de dois aparelhos no mesmo Wi-Fi. Nenhuma mexe na sua config do
ryx, no seu `~/.ssh` nem nos seus serviços. Mande o resumo ou os relatórios no fim, mesmo se der FAIL.

## 1. Só o celular

No Termux, com o celular na tomada:

```sh
pkg install python git openssh termux-services
```

Na pasta do ryx:

```sh
sh scripts/testar-no-aparelho.sh
```

Quando ele pedir, feche o Termux de verdade (notificação → Exit), abra e rode **o mesmo comando** de novo. O resumo sai na
tela. Fecha as linhas A15-6, A15-7, A15-11, A15-13 e parte da A15-15 de [COMPATIBILITY.md](../reference/COMPATIBILITY.md).

## 2. Rede mesh entre dois aparelhos

O celular recebe a tarefa; o outro envia. O outro pode ser um segundo Android com Termux, um Linux ou um PC com Windows
**dentro do WSL** (no PowerShell não funciona: o ryx não pareia no Windows puro). Os dois precisam do mesmo commit do ryx.

No outro aparelho, se for WSL ou Ubuntu (Python 3.11 ou mais novo):

```sh
sudo apt install python3 git openssh-client
```

No celular:

```sh
python scripts/testar-mesh-em-casa.py recebe
```

No outro, ao mesmo tempo:

```sh
python3 scripts/testar-mesh-em-casa.py envia
```

Depois é seguir as duas telas:

1. Cada um mostra um **cartão** (linha que começa com `RYX1`). Mande para o outro aparelho e cole lá. Não tem segredo, mas
   tem o IP local e o usuário do Termux.
2. Digite os 6 últimos caracteres da impressão digital, **lendo na tela do outro aparelho**. É isso que prova que ninguém
   trocou o cartão no caminho.
3. O lado que envia mostra PAUSA 1 a 5. Em cada uma, aperte Enter primeiro no celular e depois no outro.
4. No meio, o celular pede para **desligar o Wi-Fi** e, depois, para religar.
5. No fim, cada lado diz se tudo passou.

Os relatórios ficam em `~/ryx-verificacao/relatorio-mesh-recebe.txt` e `relatorio-mesh-envia.txt`.

| Se aparecer | Faça |
|---|---|
| `não alcancei o outro aparelho` | os dois no mesmo Wi-Fi, fora da rede de convidados; no roteador, desligue o isolamento de aparelhos |
| `o aparelho não voltou com o IP …` | reserve o IP do celular no roteador e rode de novo |
| `não comecei: … sem Wi-Fi` | ligue o Wi-Fi ou informe o IP: `recebe --ip 192.168.1.20` |
| `o sshd do teste não subiu` | outra coisa usa a porta 8023: `recebe --porta 8024` |
| `este nó não aceita agora` antes da PAUSA 5 | celular quente, com pouca memória ou bateria: ponha na tomada e espere |

O que este teste **não** prova: PC pelo WSL não conta como segundo aparelho no MVP; e o worker que morre no meio (em vez da
rede) só foi testado em contêiner.
