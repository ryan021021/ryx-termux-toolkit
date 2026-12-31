# Como acrescentar

Cada coisa nova tem um lugar só. Se a sua mudança pede mexer em muitos arquivos, o lugar provavelmente é outro.

| Quero acrescentar | Mexo em | O teste que cobra |
|---|---|---|
| **App na loja** | uma entrada em `shop/apps.py`. Antes, instale e abra o app num celular: só entra o que foi medido (ADR-0017 e 0031) | `unit/shop/test_store.py` |
| **Serviço de IA que fala a API da OpenAI** | uma linha em `PROVIDERS`, em `ai/accounts.py` | `unit/ai/test_accounts.py` |
| **Outro jeito de falar com uma IA** | um arquivo em `ai/adapters/`, com o contrato `Provider` de `ai/providers.py`, e uma linha em `build` | `unit/ai/test_providers.py` |
| **Modelo pronto de agente** | uma entrada em `TEMPLATES`, em `ai/templates.py` | `unit/ai/test_agents.py` |
| **Tipo de tarefa** | uma função que confere, uma que faz e uma linha em `KINDS`, em `work/kinds.py`. Só tipo com `read_only` vem de outro aparelho | `unit/work/test_taskqueue.py` |
| **Mensagem entre aparelhos** | os campos em `MESSAGE_BODY`, em `network/wire.py`, e quem atende em `handlers`, em `network/mesh_tasks.py`. Se ela muda algo, entra em `WRITING` | `unit/network/test_mesh_tasks.py` |
| **Rotina automática** | uma entrada em `ROUTINES`, em `ops/routines.py`, com limite de tempo | `unit/modules/test_automation.py` |
| **Botão no painel** | uma `Action` em `dashboard/service/actions.py`. É sempre um comando do `ryx` que já existe | `unit/dashboard/test_panel_actions.py` |
| **Assunto novo no painel** | um arquivo em `dashboard/service/` com uma classe que herda de `Base`, e o nome dela em `Service` | `unit/dashboard/test_panel_data.py` |
| **Endereço no painel** | `READ_PATHS` ou `ACTION_PATHS` em `dashboard/panel.py`. As conferências de `guard.py` já valem para ele | `security/test_panel_http.py` |
| **Parte da página** | um arquivo `static/panel-ASSUNTO.js`, com o nome em `SCRIPTS` (`dashboard/panel.py`) e em `panel.html` | `security/test_panel_http.py` |
| **Seção no terminal** | uma função que desenha, uma linha em `TABS` e a conta em `GROUPS`, em `terminal/screen_map.py` | `unit/terminal/test_screen.py` |

## Um comando novo

1. Ponha a regra no grupo do assunto (`host/`, `network/`, `shop/`…), sem `argparse` e sem `print`.
2. Crie `modules/nome.py` com `SPEC`, `add_parser` e `run(args, ctx)`: ele lê os argumentos, chama a regra e escreve a resposta.
3. Some o nome a `MODULE_NAMES`, em `core/registry.py`, e a `config/modules.toml`.
4. Se grava alguma coisa, passe por `permissions.decide`: sem `--apply`, só mostra o que faria.
5. Escreva o teste e a linha em [Comandos](../reference/COMMANDS.md) e em [Módulos](../architecture/MODULES.md).

## O que o repositório cobra sozinho

`tests/unit/project/test_structure.py` reprova:

- arquivo Python com mais de 600 linhas, ou JavaScript com mais de 400;
- import de um grupo para outro de cima, sem exceção;
- módulos que se importam em círculo;
- arquivo solto fora de um grupo, e link quebrado em documento.

## Dividir um arquivo que cresceu

1. Separe por assunto, não por tamanho. Se é difícil dar nome à parte, ela ainda não é uma parte.
2. Quem usa passa a importar do lugar novo. Não deixe o arquivo antigo repassando nomes.
3. Chame como `modulo.funcao()` o que algum teste troca. `from modulo import funcao` guarda uma cópia, e a troca não pega.
