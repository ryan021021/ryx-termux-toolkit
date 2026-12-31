# ADR-0031: Programas de fora do Termux na loja

Estado: ACEITA (31/12/2026), a pedido do mantenedor. Muda o item 2 da [0017](0017-loja-de-apps.md), que só aceitava o repositório do
Termux. Provas no Galaxy A15 em [COMPATIBILITY.md](../reference/COMPATIBILITY.md).

## Contexto

Os bots e agentes mais novos saem primeiro no npm e no PyPI, e muitos nunca chegam ao Termux. Mandar a pessoa rodar `npm install -g` abre
a porta que a loja evita: qualquer versão, com script de instalação que executa antes de alguém olhar.

## Decisão

1. **Só o que está na vitrine,** com nome, registro e versão exata escritos em `src/ryx/shop/store.py`, e só depois de aberto num celular.
   Pacote qualquer do npm ou do PyPI não se instala pela loja.
2. **Nada executa durante a instalação.** O npm vai com `--ignore-scripts`; o pip, com `--only-binary=:all:`. O que exige compilar fica fora.
3. **Dependência nova demais não entra:** `--before` e `--uploaded-prior-to` com o dia da prova. Quem confere o conteúdo é cada registro,
   pelo resumo que ele publica.
4. **Cada programa numa pasta só dele** (`~/.local/share/ryx/programas/APP`), montada ao lado. Ela só troca de lugar depois que a versão
   confere e o programa abre com `--version`.
5. **Atualizar app no ar copia os dados antes.** Se o novo não responder, voltam o programa anterior e os dados.
6. **O comando no terminal** é um arquivo pequeno em `$PREFIX/bin`, com a marca do ryx. Nome que já é de outro programa não é tocado.
7. **Toda página de programa de fora nasce com senha sorteada,** em `ryx-apps/APP/senha.txt`: o Node-RED, por exemplo, roda comando.
8. A memória medida aparece antes de instalar, ao lado do que o celular tem livre.

Na mesma mudança, para qualquer app da loja:

- **Porta ocupada não impede mais.** O app vai para uma livre entre 8700 e 8799, anotada em `loja.json`. Se a config que ele já escreveu
  traz a porta, a loja avisa em vez de mudar.
- **Pacote que já traz um serviço com o mesmo nome** (Transmission, Mosquitto e Tor) usa `APP-ryx` na loja.
- **Serviço do ryx que ignora o pedido de parar** tem uns 30 segundos e então é encerrado à força. Serviço da pessoa, não.

## Riscos e limites

- **Sem isolamento:** o programa lê o mesmo que o Termux lê, como qualquer app da loja.
- Correção de segurança de uma dependência só chega quando a vitrine muda de versão.
- Quando o Termux troca a versão do Python, os do PyPI param até reinstalar. `store update` faz isso sozinho.
- Tamanho e memória foram medidos num aparelho arm64; em outros mudam.
- Hermes Agent, n8n e outros que pedem Python antigo, glibc ou compilar ficaram fora.
