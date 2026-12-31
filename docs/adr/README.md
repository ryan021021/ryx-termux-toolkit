# Registros de decisão (ADR)

Uma decisão por arquivo: contexto, decisão, consequências e estado (`PROPOSTA`, `ACEITA`, `SUBSTITUÍDA`).
Mudar uma decisão aceita exige ADR nova que aponte a antiga.

| ADR | Título | Estado |
|---|---|---|
| [0001](0001-nucleo-stdlib.md) | Núcleo em Python só com a biblioteca padrão | ACEITA |
| [0002](0002-classes-de-risco.md) | Classes de risco L0–L3 sobre o `decide()` atual | PROPOSTA |
| [0003](0003-capacidades-com-frescor.md) | Capacidades com estado e frescor | ACEITA |
| [0004](0004-transporte-do-mesh.md) | Transporte e identidade do mesh pelo OpenSSH | ACEITA (v1 no Linux; revisão independente pendente) |
| [0005](0005-nome-provisorio.md) | Nome provisório, pacote continua `ryx` | ACEITA |
| [0006](0006-nome-de-trabalho-cephalomesh.md) | Nome de trabalho: cephalomesh | SUBSTITUÍDA pela 0013 |
| [0007](0007-catalogo-de-apps.md) | Catálogo de apps: manifesto por app, recusa por padrão | PROPOSTA; formato usado pela 0017 |
| [0008](0008-agendador.md) | Agendador: elimina antes de escolher | ACEITA para o Linux |
| [0009](0009-adaptadores-de-ia.md) | Adaptadores de IA: contrato único, local e sem troca automática | ACEITA para o Linux |
| [0010](0010-termux-e-interrupcao.md) | Termux: interrupção segura e nada liga sozinho | ACEITA para o Linux |
| [0011](0011-confiabilidade.md) | Confiabilidade: na dúvida, pendente; a tarefa pode repetir | ACEITA para o Linux |
| [0012](0012-painel-local.md) | Painel local, só enquanto o comando está aberto | ACEITA para o Linux |
| [0013](0013-marca-kraken-mesh.md) | Marca KRAKEN MESH, só em texto por enquanto | ACEITA (busca de marca pendente) |
| [0014](0014-celular-como-servidor.md) | O celular como servidor, com serviços no runit | ACEITA para o Termux em contêiner |
| [0015](0015-bot-do-telegram.md) | Bot do Telegram, só para o dono | ACEITA para o Linux |
| [0016](0016-frota-de-celulares.md) | Frota: vários celulares no lugar de uma VPS | PROPOSTA |
| [0017](0017-loja-de-apps.md) | Loja de apps, pelo apt do próprio Termux | ACEITA (aparelho pendente) |
| [0018](0018-agentes-grok-e-ia-no-bot.md) | Agentes que rodam sozinhos, Grok e a IA do bot | ACEITA (aparelho e API real pendentes) |
| [0019](0019-painel-completo-e-app.md) | Painel completo, no navegador, no terminal e como app | ACEITA (Android pendente) |
| [0020](0020-contas-de-ia.md) | Contas de IA, várias e com login direto | ACEITA (conta real pendente) |
| [0021](0021-um-aparelho-pensa-pelo-outro.md) | Um aparelho pensa pelo outro | ACEITA (aparelhos reais pendentes) |
| [0022](0022-fontes-dos-agentes.md) | O que um agente pode ler, e quando ele acorda | ACEITA |
| [0023](0023-bots-de-ia.md) | Vários bots de IA, com convidados | ACEITA (Telegram real pendente) |
| [0024](0024-servidor-sempre-ligado.md) | Servidor sempre ligado, com uma guarda | ACEITA (reinício real pendente) |
| [0025](0025-arquivos-do-servidor.md) | Arquivos do servidor, em prateleiras | ACEITA |
| [0026](0026-projetos-no-ar.md) | Projetos seus no ar, com volta automática | ACEITA (npm e git no aparelho pendentes) |
| [0027](0027-varios-celulares-um-servidor.md) | Vários celulares, um servidor | ACEITA (dois celulares reais pendentes) |
| [0028](0028-git-pelo-painel.md) | Baixar do Git e pôr no ar pelo painel | ACEITA |
| [0029](0029-app-android.md) | Um app que prepara tudo e abre o painel | ACEITA (celular sem Termux pendente) |
| [0030](0030-dados-dos-apps.md) | Dados dos apps: cópia, volta e um toque só | ACEITA |
| [0031](0031-programas-de-fora-do-termux.md) | Programas de fora do Termux na loja | ACEITA |
| [0032](0032-fontes-inteiras-na-loja.md) | Fontes inteiras na loja | ACEITA |
| [0033](0033-entrar-na-rede-por-codigo.md) | Entrar na rede por código | ACEITA |
| [0034](0034-computador-controla-o-celular.md) | O computador controla o celular | ACEITA |
