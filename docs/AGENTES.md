# Agentes e bots no celular

O celular pode ser o lugar fixo dos seus programas, sem computador nem VPS paga. O runit religa o que cair. Mesmo assim o Android
pode encerrar o Termux inteiro: os passos abaixo diminuem a chance, não garantem 24 horas no ar.

Situação: testado no Linux e no Termux em contêiner. Em aparelho real e com o Telegram real, **NOT RUN**.

## 1. Difícil de desligar

1. Nas configurações do Android, app Termux, Bateria: **Sem restrições**. `ryx server status` mostra a dica da sua marca.
2. Deixe na tomada e no Wi-Fi.
3. Para voltar sozinho depois de reiniciar: instale o app Termux:Boot, abra uma vez, ponha `[worker] profile = "dedicated"` na
   config e rode `ryx server boot install --apply --yes`. Isso segura o aparelho acordado e gasta bateria; no celular do dia a dia,
   pense antes.

## 2. O bot do Telegram

1. No Telegram, fale com o **@BotFather**, mande `/newbot` e copie o token. Quem tem o token controla o bot: não mande a ninguém.
2. No Termux:

```sh
pkg install termux-services
ryx bot setup --apply --yes
```

3. Cole o token quando pedir (ele não aparece) e abra o link mostrado, para o bot saber que você é o dono.
4. Deixe no ar:

```sh
ryx server create bot --apply --yes --exec ryx bot run
ryx server start bot --apply --yes
ryx server enable bot --apply --yes
```

Mande `/estado` ou `/servicos`. Ligar, parar e religar pedem confirmação, e ele avisa sozinho quando um serviço cai ou volta. Token vazado: `/revoke` no @BotFather e `setup` de novo.

## 3. Outro agente ou bot seu

Qualquer programa que rode sem perguntar nada no terminal vira serviço do mesmo jeito, e aparece no bot e no painel:

```sh
ryx server create meu-agente --dir ~/meu-agente --apply --yes --exec python agente.py
```

- Ele roda com as permissões do Termux, **sem isolamento**: lê seus arquivos e não tem teto de memória. Hospede só o que você confia.
- Chave de API vai num arquivo só seu (`chmod 600`) que o programa lê, nunca no comando: o comando fica gravado.
- Agente que usa modelo na nuvem gasta a conta de quem fornece o modelo. O ryx não controla esse gasto.
- Modelo local pesado esquenta e drena o celular. Meça antes de deixar ligado.
