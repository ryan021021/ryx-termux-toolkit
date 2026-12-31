# Agentes e bots no celular

O celular é o lugar fixo dos seus programas, sem computador nem VPS paga. O runit religa o que cair e a guarda avisa. Mesmo
assim o Android pode encerrar o Termux inteiro: os passos abaixo diminuem a chance, não garantem 24 horas no ar.

Situação: a suíte passa num Galaxy A15. Com contas de IA e Telegram de verdade, **NOT VERIFIED**.

## 1. Sempre ligado

```sh
ryx server always                 # confere e diz o que falta
ryx server always --apply --yes   # liga: início com o aparelho, guarda, painel, agentes e bots
```

No Android: app Termux, Bateria, **Sem restrições**; `ryx server status` mostra a dica da sua marca. Deixe na tomada. Para
voltar depois de reiniciar, instale o app Termux:Boot e abra uma vez.

## 2. Uma conta de IA

```sh
ryx accounts login openrouter --apply --yes    # entra pelo site, sem digitar chave
ryx accounts connect groq --apply --yes        # ou com a sua chave, que não aparece
```

`ryx accounts providers` lista os serviços. Modelo no próprio aparelho também serve, e nada sai dele.

## 3. Agentes que rodam sozinhos

```sh
ryx agents create vigia --brain conta:openrouter --template vigia --allow sim --apply --yes
ryx agents serve --apply --yes
```

Rodam de tempos em tempos, numa hora marcada ou quando algo acontece (bateria, calor, serviço que caiu). Podem ler o estado do
aparelho, uma página, um arquivo ou a resposta de outro agente. Só escrevem texto: nenhum roda comando.

## 4. O bot que controla o servidor

No Telegram, fale com o **@BotFather**, mande `/newbot` e copie o token. Quem tem o token controla o bot.

```sh
ryx bot setup --apply --yes    # pede o token e mostra o link que diz quem é o dono
ryx bot serve --apply --yes
```

Mande `/estado` ou `/servicos`. Ligar, parar e religar pedem confirmação, e ele avisa sozinho quando um serviço cai ou volta. Token vazado: `/revoke` no @BotFather e `setup` de novo.

## 5. Bots de IA, quantos quiser

```sh
ryx bot add atendente --apply --yes                                   # o token dele, sem aparecer
ryx bot edit atendente --brain conta:openrouter --style atendente --power sim --allow sim --apply --yes
ryx bot invite atendente --apply --yes                                # vale um dia e uma pessoa
```

Cada um tem dono, jeito, memória e tetos próprios. Convidado só conversa.

## 6. Outro agente ou bot seu

Qualquer programa que rode sem perguntar nada no terminal vira serviço do mesmo jeito, e aparece no bot e no painel:

```sh
ryx server create meu-agente --dir ~/meu-agente --apply --yes --exec python agente.py
```

- Ele roda com as permissões do Termux, **sem isolamento**: lê seus arquivos e não tem teto de memória. Hospede só o que você confia.
- Chave de API vai num arquivo só seu (`chmod 600`) que o programa lê, nunca no comando: o comando fica gravado.
- Agente que usa modelo na nuvem gasta a conta de quem fornece o modelo. O ryx não controla esse gasto.
- Modelo local pesado esquenta e drena o celular. Meça antes de deixar ligado.
