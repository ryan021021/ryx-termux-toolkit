# ADR-0033: Entrar na rede por código

Estado: ACEITA (31/12/2026). Completa a ADR-0004 (mesh pelo OpenSSH) e a ADR-0027 (cartão).

## Problema

Juntar dois celulares pedia terminal nos dois, um cartão longo, 16 letras de conferência, e tudo de novo no caminho contrário.
Quem não é da área parava no meio.

## Decisão

Um aparelho mostra um código de 24 letras e números; o outro digita; a pessoa vê o nome do outro na tela do primeiro e diz sim.
Os dois lados se registram nesse sim, sem nenhuma permissão.

- **Código:** IPv4, porta, segredo sorteado de 64 bits e uma conferência de 8 bits, em base 32 sem I, L, O e U.
- **Porta:** aberta só no endereço da rede, só enquanto o convite vale (5 minutos, ou mais 1 depois do sim), em número sorteado.
- **Conversa:** os dois cartões vão com HMAC-SHA256 do segredo sobre um número de uso único. Sem o segredo ninguém entra, nem troca a
  chave no caminho. O cartão não tem segredo; a chave privada nunca sai do aparelho.
- **Uso único:** o primeiro cartão certo prende o convite. Trinta tentativas erradas fecham.
- **Só para perto:** código com endereço da internet é recusado, para ninguém fazer o celular chamar um servidor de fora.
- **Depois:** tudo continua pelo OpenSSH, com `restrict,command=` e a chave do sshd fixada (ADR-0004). No Termux, o sim também liga o
  sshd, só com chave; a tela avisa antes. Windows e quem não tem sshd só chamam.
- **Voltar:** chave já revogada pode voltar por este caminho, porque há uma pessoa aprovando; a tela avisa que ela já saiu, e as
  permissões antigas não voltam.

Duas mensagens novas no RPC, e cada uma só mexe em quem a mandou:

- `leave`: quem tira um aparelho da rede avisa, e ele também tira este. O acesso é cortado **antes** do aviso.
- `moved`: o Wi-Fi trocou o endereço, e a guarda conta aos pares. Só aceita endereço da rede; a chave do sshd não muda.

## Por que não

- **QR:** precisa de câmera e de permissão a mais. Pode vir depois, com o mesmo código dentro.
- **Achar sozinho na rede (mDNS):** o Android restringe, e diz a todos no Wi-Fi que há um servidor.
- **Senha curta de 6 números:** pediria um protocolo de senha (PAKE), que a biblioteca padrão não tem; criar um à mão é proibido aqui.
  Com 64 bits sorteados, adivinhar o segredo gravando a conversa não cabe em 5 minutos.

## Limites

- Os dois precisam estar no mesmo Wi-Fi ou na mesma VPN. Rede de visitante costuma impedir um aparelho de ver o outro.
- Se os dois mudarem de endereço ao mesmo tempo (roteador trocado), um não acha o outro: junte de novo.
- Quem está na rede pode atrapalhar o convite, ocupando a porta ou errando 30 vezes. Não consegue entrar.
