# ADR-0027: Vários celulares, um servidor

Estado: ACEITA (31/12/2026), a pedido do mantenedor. Cumpre as etapas 3 e 4 da [0016](0016-frota-de-celulares.md) sobre o mesh da
[0004](0004-transporte-do-mesh.md). Provada com aparelhos simulados na mesma máquina; entre dois celulares reais: NOT VERIFIED.

## Decisão

1. **Parear por cartão.** `ryx node card` mostra uma linha com id, chave pública, endereço, porta, usuário e chave do `sshd`, sem segredo.
   `ryx node join` lê essa linha e segue o mesmo caminho do `pair`.
2. **Quem prova é a conferência.** São 16 letras (80 bits) do SHA-256 do cartão inteiro, lidas na tela do outro aparelho. Quem trocar a
   chave ou o endereço no caminho muda a conferência. Ela é mais ampla que a impressão digital digitada no `pair`, que não cobre o endereço.
3. **Visão de todos ao mesmo tempo.** `ryx node fleet` pergunta a todos em paralelo. Quem não responde aparece fora do ar, sem medida antiga
   nem inventada. O que o par responde é texto de fora: só passam número, sim ou não, e nome limpo.
4. **Serviço de longe, sem shell.** Com `ryx node grant PAR servicos`, o par vê os serviços daqui e liga, para ou religa os criados pelo ryx.
   Não cadastra, não apaga, não troca comando, e não toca no `sshd`, na guarda nem no que a pessoa criou à mão.
5. **Troca automática de dono fica para depois.** Precisa de maioria (0016, item 3) e de três aparelhos reais para provar.

## Qualquer marca

`ryx server phone` diz marca, chip, memória e versão, e o que costuma derrubar o servidor: economia de bateria da marca, limite de 32
processos filhos do Android 12 em diante, Termux da Play Store, processador de 32 bits e pouca memória. As dicas por marca vêm de
dontkillmyapp.com. O Android não deixa medir se foram seguidas, então saem como aviso, nunca como conferido.
