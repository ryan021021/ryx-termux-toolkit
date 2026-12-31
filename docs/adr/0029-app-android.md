# ADR-0029: Um app que prepara tudo e abre o painel

Estado: ACEITA (31/12/2026), a pedido do mantenedor. Completa a [0019](0019-painel-completo-e-app.md) e a
[0020](0020-contas-de-ia.md).

## Problema

Quem baixa o projeto precisava instalar o Termux, digitar comandos e achar o painel. Em celular, isso afasta quase todo mundo.

## Decisão

1. **Um app Android pequeno, em Java, sem biblioteca de fora** (`android/`, pacote `mesh.kraken.app`, Android 7 ou mais novo). Ele leva o
   ryx dentro, do commit em que foi montado. `scripts/montar_apk.py` monta com as ferramentas do SDK, sem Gradle e sem baixar nada.
2. **O servidor continua no Termux.** O app não roda o servidor: ele prepara, abre e mostra. Se o app sair, o servidor segue no ar.
3. **Um passo por vez na tela, e só depois o painel.** Termux instalado; permissão do Android para falar com ele; a config do Termux, com a
   pasta escolhida pela pessoa; programas; ryx; servidor. Cada parada diz o que falta. Nada disso pede root.
4. **O Termux vem do GitHub oficial dele, com a soma conferida.** As quatro somas (uma por arquitetura) estão no código. Quem instala é o
   Android, com a pergunta dele na tela.
5. **O pacote do ryx passa por dentro do aparelho**: o app abre uma porta em `127.0.0.1`, com um caminho sorteado e prazo de 15 minutos. O
   script confere a soma antes de abrir, guarda a versão anterior e recusa um comando `ryx` que não seja nosso.
6. **O painel aparece numa janela do app**, sem ponte para o Android: página nenhuma ganha poder sobre o celular. Site de fora abre no
   navegador, longe da sessão.
7. **Programa de IA abre com um toque, no terminal do Termux.** O painel pede `kraken://entrar/NOME` ou `kraken://abrir/NOME`; o app só
   atende toque de verdade e nome simples, e o ryx confere o nome na lista fechada dele. O login acontece entre a pessoa e o programa.

8. **App novo atualiza o servidor sozinho**, uma tentativa por versão. Se a versão nova não responder, o script volta para a anterior e o
   app avisa e entra. Só os serviços do Kraken são religados.

## Alternativas

- **Colar o código do Claude Code no painel.** Recusada: a Anthropic não deixa outro programa receber nem repassar o login dela
  ([regra](https://code.claude.com/docs/en/legal-and-compliance)).
- **App com Termux embutido.** Seria um fork para manter, com atualização de segurança por nossa conta.
- **Loja do Google.** O app pede permissão que a loja restringe. Fica para quando houver versão pública.

## Consequências e limites

- Provado num Galaxy A15 com Android 16, com o Termux já instalado. Celular sem Termux, outras marcas e outras versões: NOT RUN.
- A chave de teste não serve para publicar. A versão pública precisa de uma chave própria, guardada para sempre: sem ela não há atualização.
- `allow-external-apps` vale para todo app com a permissão do Termux. O Android pergunta por app, e o ryx deixa cópia da config de antes.
- Outro app do aparelho pode ocupar a porta 8765 antes do painel. O endereço de entrada sai do próprio ryx e vale uma vez, mas a página de
  outro servidor apareceria na janela. Está em [THREAT_MODEL](../security/THREAT_MODEL.md).
