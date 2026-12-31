# ADR-0032: Fontes inteiras na loja

Estado: ACEITA (31/12/2026), a pedido do mantenedor. Completa a [0017](0017-loja-de-apps.md). Provas em
[COMPATIBILITY.md](../reference/COMPATIBILITY.md).

## Contexto

A vitrine tem pouco mais de cem apps escolhidos um a um, e o Termux tem milhares. A busca já achava os do repositório principal, mas
ninguém via o que existe sem saber o nome.

## Decisão

1. **Fonte inteira em vez de app por app:** Termux (sempre ligada), Termux gráfico, Comunidade (TUR) e Termux root. Em 31/12/2026, para
   aarch64, tinham 3083, 1210, 778 e 99 pacotes.
2. **Ligar é instalar o pacote que o próprio Termux publica para isso** (`x11-repo`, `tur-repo`, `root-repo`). Ele traz endereço e chave;
   o ryx não escreve endereço nem importa chave. Todo download é conferido pelo apt contra a assinatura da fonte.
3. **A comunidade não passa na frente do Termux.** Ela entra com prioridade menor no apt: pacote de mesmo nome continua vindo do Termux.
4. **Nada liga sozinho.** Cada fonte é um toque com confirmação, e desligar não apaga o que foi instalado.
5. **Assunto por regra fixa,** sobre o nome e a descrição do pacote. O que só serve a outro programa fica separado.
6. A vitrine continua: é nela que estão os apps que o ryx sabe pôr no ar, copiar e atualizar com volta.

## Riscos e limites

- Quem assina uma fonte pode pôr qualquer coisa nela, e o pacote roda com as permissões do Termux. Por isso só entram fontes que o Termux
  oferece no próprio repositório.
- Pacote fora da vitrine não foi testado pelo ryx num celular, e a tela não diz que foi.
- npm e PyPI continuam só com versão fixa ([0031](0031-programas-de-fora-do-termux.md)): lá qualquer pessoa publica sem revisão.
- O Debian dentro do celular, pelo `proot-distro`, ficou para depois.
