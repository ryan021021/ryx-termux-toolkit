# ADR-0012: Painel local, só enquanto o comando está aberto

Estado: ACEITA (26/12/2026). Tela refeita do zero em 30/12/2026. Testado no Linux. Num Galaxy A15 (Termux,
Android 16) ele rodou com os dados reais, visto do navegador do computador por um túnel SSH; no navegador do Android, NOT RUN.

## Contexto

A v2.1 §18 (fase 7) pede um painel cuja ação tenha a mesma permissão da CLI e em que todo estado venha de fonte real ou
apareça como "desconhecido". Não havia painel nem framework de tela no repositório.

**Exceção à ordem das fases:** a fase 7 foi aberta em 26/12/2026 a pedido do mantenedor, antes de as fases 2 e 5 cumprirem a
saída, que exige aparelho real. Elas seguem **não concluídas**.

## Decisão

1. **`ryx panel` sobe um servidor HTTP da biblioteca padrão em primeiro plano.** Só em `127.0.0.1`, sem opção de endereço.
   A porta é sorteada; `--port` fixa uma. Nada liga sozinho, e fechar o comando encerra tudo.
2. **Cada seção chama a função que o comando da CLI usa** (`doctor`, `scheduler facts`, `tasks`, `node`,
   `ai`, `automation`, `modules`, `info`). O que não foi
   medido vai como nulo e a tela escreve "desconhecido". Seção ilegível aparece como erro, nunca como vazia.
3. **Abrir o painel não fala com ninguém.** Presença é a última resposta anotada. Adaptador de IA que só dá para conferir
   abrindo conexão ou processo fica desconhecido, com o comando que confere.
4. **Uma ação só: cancelar tarefa em `QUEUED`.** Ela chama a função de `ryx tasks cancel`, com o mesmo `permissions.decide`.
   Primeiro simula e recebe o hash do plano (ADR-0002); confirmar manda esse hash, e se a tarefa mudou nada acontece. Config e
   módulos são relidos a cada pedido: módulo desligado ou config inválida fecham a ação como fecham o comando.
5. **Sessão.** O endereço mostrado leva um token de 256 bits que vale um acesso; ele é trocado por um cookie `HttpOnly`,
   `SameSite=Strict`, e some do endereço. Todo pedido confere `Host`; `Origin` é conferido quando vem e obrigatório em POST, que
   também exige a prova contra CSRF. As comparações são em tempo constante.
6. **Limites.** Corpo de 1 KiB, 10 s para o pedido inteiro chegar, 16 conexões, uma medida guardada por 15 s. Erro interno
   vira 500 sem detalhe, e nenhum pedido é registrado, porque o primeiro leva o token.
7. **Tela.** Três arquivos próprios em `src/ryx/static/`, sem nada de fora. O texto entra por `textContent`, a CSP proíbe script
   inline e o servidor mascara segredo e caractere de controle. O letreiro é o vetor de `assets/banner.svg`.
   O bicho da abertura é um mostrador, não a marca (ADR-0013): cada braço segura um serviço ou um par, e braço sem dono fica
   recolhido. Ele é desenhado no navegador a partir do estado, e o texto alternativo diz o mesmo que o desenho.
8. **Os arquivos vão dentro do pacote pip**, ao contrário de `templates/` e `config/`: são código da mesma versão do servidor, e
   uma cópia editável na pasta de dados mudaria o que roda com a sessão aberta.
9. **Políticas, compatibilidade e o que espera a pessoa são só leitura.** Limites vêm de `scheduler.limits`; rotinas, do
   orçamento e da mesma recusa de `ryx automation run`; módulos, de `ryx modules`. A compatibilidade mostra o que foi detectado
   neste nó e o que isso libera ou bloqueia, sem afirmar que a plataforma foi testada. Espera decisão a liberação de par
   gravada que não vale mais; renovar continua na CLI.

10. **Histórico só da aba.** O traço de cada medida usa o que a própria aba leu desde que abriu, até 240 pontos. Nada é gravado,
    e medida que falhou vira buraco, não linha reta.
11. **A busca copia, não roda.** `GET /api/commands` devolve os comandos do próprio parser da CLI, com os módulos ligados agora.
    Página e serviço abrem; comando vai para a área de transferência.

## Riscos e limites

- **O cookie vale para `127.0.0.1` em qualquer porta.** Os navegadores não separam cookie por porta: outro servidor local que
  você abra no mesmo navegador recebe o cookie do painel e pode usá-lo enquanto o painel estiver aberto. Desligar o painel
  invalida a sessão.
- HTTP sem TLS: quem é root no aparelho, ou lê o terminal antes do primeiro acesso, entra. Com a saída redirecionada para um
  arquivo, o token fica nele até ser usado.
- Outro app do aparelho não lê nada, mas pode ocupar as 16 conexões e deixar o painel lento.
- O painel mostra caminhos, nome de arquivo, endereço dos pares e o fim do log. Não mostra chave nem conteúdo ou resultado
  de tarefa. A máscara de segredo pega os formatos conhecidos, não todos.
- O token vale um acesso: para outro navegador, rode o comando de novo.
- Fora desta versão: rodar a fila, reenviar, parear, liberar, revogar, aprovar ou renovar liberação, matriz de plataformas
  testadas, conversar com a IA e acesso de outro aparelho. Continuam só na CLI.
- Sem teste automático de navegador na suíte (exigiria dependência). A tela foi conferida à mão no Chromium.
