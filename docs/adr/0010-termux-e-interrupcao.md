# ADR-0010: Termux: processo pode morrer a qualquer hora, e nada liga sozinho

Estado: ACEITA para o Linux (26/12/2026). Implementado e testado no Linux; em aparelho, NOT RUN.

## Contexto

A v2.1 §18 (fase 5) pede detecção, perfil de pouca memória, boot opcional, interrupção segura, armazenamento e bateria,
diagnóstico do Android e testes de instalar e remover. O Android 12+ encerra processos do Termux com o sinal 9, que não
deixa rodar limpeza. No ryx, isso deixava `tasks.lock` para trás e a fila parava até alguém apagar o arquivo.

**Exceção à ordem das fases:** o mantenedor autorizou em 26/12/2026 abrir a fase 5 no Linux, sem contar nada como testado
em aparelho. A fase 5 segue **não concluída**: a saída dela exige rodar nos ambientes listados.

## Decisão

1. **A trava da fila é do kernel** (`flock`): solta quando o processo morre. O arquivo `tasks.lock` fica no lugar e não
   quer dizer nada. No Windows, sem `flock`, continua valendo a existência do arquivo.
2. **SIGHUP (terminal fechado) e SIGTERM viram exceção**: a limpeza roda, a tarefa volta à fila na hora e a saída é 128 +
   sinal. A tentativa conta. Com o sinal 9, a tarefa espera o prazo (lease) e volta depois.
3. **Até 2 GB de memória total**, qualquer perfil perde a tarefa pesada e fica com uma tarefa aberta. Total não medido não
   muda nada.
4. **Início no boot é opcional**, pelo app Termux:Boot: `ryx automation boot install --apply --yes`. Roda a fila uma vez e
   termina; sem `termux-wake-lock` e sem processo residente. O perfil `personal` é recusado. O script leva o próprio
   SHA-256, e o ryx não toca em arquivo que não escreveu ou que mudou. O `uninstall.sh` tira o script.
5. **O `doctor` diz só o que mede**: versão do Android, risco do sinal 9 a partir do 12, pouca memória e pasta do ryx no
   armazenamento compartilhado. O ryx não desliga proteção do Android nem pede root.

## Consequências

- O ryx não sabe se o Termux:Boot está instalado nem se já foi aberto, e diz isso em vez de supor.
- Nada promete ficar rodando: o que existe é retomar depois.
- Um ryx anterior a esta mudança, usado sobre a mesma pasta, acha o `tasks.lock` e recusa escrever; basta apagá-lo.
- Os 2 GB são um ponto de partida tirado do que o Android chama de aparelho de pouca RAM, não uma medida nossa.
- Fora daqui: horário de silêncio, limite de dados móveis e perfil `inference`.

## Fontes

README do [Termux:Boot](https://github.com/termux/termux-boot) e do [termux-app](https://github.com/termux/termux-app).
