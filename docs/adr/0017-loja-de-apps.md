# ADR-0017: Loja de apps, pelo apt do próprio Termux

Estado: ACEITA (30/12/2026), a pedido do mantenedor. Usa o validador da [0007](0007-catalogo-de-apps.md) e os serviços da
[0014](0014-celular-como-servidor.md). Testada com um apt falso; instalar de verdade num aparelho: NOT RUN.

## Decisão

1. **A vitrine é fixa** (`src/ryx/store.py`, 65 apps). Fora dela, `search` procura na lista que o aparelho já baixou, sem abrir conexão.
2. **Só o repositório que o Termux já usa.** O ryx não baixa arquivo nem script de site; quem confere assinatura é o apt.
3. **O apt simula antes.** `apt-get -s` diz o que entra, atualiza e sai. Instalação que apagaria outro pacote é recusada.
4. **Pacote de que o servidor precisa não sai,** nem por dependência (`PROTECTED`: python, openssh, runit, bash e outros).
5. **App com página sobe só em `127.0.0.1`,** com o comando escrito na vitrine e o formato conferido pela 0007. Vira serviço do runit e só
   conta como pronto se responder.
6. **Desinstalar não apaga dados.** App no ar precisa sair dos serviços antes.
7. O painel abre o app por `http://localhost:PORTA`, não por `127.0.0.1`: assim o navegador não entrega a ele o cookie do painel.

Para acrescentar um app, some uma linha em `APPS`. Os testes conferem nome, porta, endereço e formato.

## Riscos e limites

- **Sem isolamento.** App instalado lê o mesmo que o Termux lê, inclusive as chaves guardadas nele. Instale só o que você confia.
- O tamanho mostrado é o do pacote, sem as dependências.
- `pkg` interrompido no meio pode deixar pacote pela metade; confira com `dpkg --audit`.
