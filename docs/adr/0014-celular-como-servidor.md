# ADR-0014 — O celular como servidor

Estado: ACEITA (28/12/2026), a pedido do mantenedor. Testada no Termux oficial em contêiner; em aparelho, NOT RUN.
Muda a 0010 (nada fica rodando) e a 0012 (uma ação só no painel).

## Contexto

O mantenedor pediu que o foco do projeto seja usar qualquer celular como servidor, com o mesh como extra. Até aqui o módulo
`server` só lia o estado do sshd.

## Decisão

1. **O supervisor é o runit do pacote `termux-services`.** Ele já é o do Termux, não pede root e religa o que cai. O ryx não tem
   processo residente próprio: escreve a pasta do serviço e fala com o `sv`.
2. **Serviço nasce parado e sem ligar sozinho.** Ligar e marcar para ligar sozinho são ordens separadas. Programa que sai com
   erro espera 10 s antes de tentar de novo, para não gastar bateria. O que não fica de pé em `start` é parado e vira erro.
3. **Toda mudança é sensível** (`--apply --yes`). O ryx só apaga serviço que ele criou e ninguém mudou, pelo hash no script.
4. **`setup` só desliga a senha do SSH se já houver chave autorizada.** Confere com `sshd -t` e desfaz se o sshd recusar.
5. **Ligar com o aparelho é opcional**, pelo Termux:Boot, e recusado no perfil `personal`. O script pega o wake-lock.
6. **O painel manda em serviço já cadastrado:** ligar, parar, religar, marcar e desmarcar, com simulação e hash do plano como o
   cancelamento de tarefa. Cadastrar e remover continuam só na CLI: a sessão do painel nunca escolhe que programa roda.
7. **Qualquer aparelho:** nada depende de marca, versão ou arquitetura. A dica de bateria por fabricante é orientação, e o que o
   Android não deixa medir (carga do processador, por exemplo) aparece como desconhecido.

## Riscos e limites

- O programa roda como o usuário do Termux: sem isolamento, sem teto de memória ou processador.
- O Android pode encerrar o Termux inteiro (economia de bateria, sinal 9 do Android 12+). Não há promessa de 24 horas no ar.
- O ryx não abre porta para a internet nem faz túnel. O endereço em que o programa escuta é escolha dele.
- Quem tem a sessão do painel pode parar o sshd e cortar o acesso remoto; a tela avisa.
- Desinstalar o ryx não tira os serviços cadastrados.
