# Registro da reorganização

31/12/2026. Só mudou o lugar das coisas: conteúdo, comandos e comportamento são os mesmos.

| Antes | Depois | Motivo |
|---|---|---|
| 70 módulos soltos em `src/ryx/` | `src/ryx/{core,work,network,host,shop,ai,dashboard,terminal,desktop}/` | uma pasta plana com nove assuntos |
| `UserError`, `Check` e afins em `src/ryx/modules/__init__.py` | `src/ryx/core/outcome.py` | a base dependia da pasta dos comandos |
| 64 testes soltos em `tests/unit/` | `tests/unit/<grupo>/` e `tests/unit/project/` | espelhar o código |
| `android/` | `apps/android/` | os programas que não são Python, juntos |
| `pc/` | `apps/pc/` | idem |
| `docs/ARCHITECTURE.md` | `docs/architecture/SYSTEM_OVERVIEW.md` | documentos por assunto |
| `docs/MODULES.md` | `docs/architecture/MODULES.md` | idem |
| `docs/{INSTALLATION,AGENTES,TROUBLESHOOTING,TESTE_EM_CASA,TROCA_DE_LINHA}.md` | `docs/guides/` | como usar |
| `docs/{COMMANDS,COMPATIBILITY}.md` | `docs/reference/` | consulta |
| `docs/{SECURITY,THREAT_MODEL}.md` | `docs/security/` | segurança |
| `docs/{DEVELOPMENT,VERIFICATION,RELEASE_CHECKLIST,ENGINEERING_CHARTER,BRAND_GUIDE}.md` | `docs/engineering/` | para quem mantém |
| `docs/specs/` | `docs/archive/specs/` | pedidos antigos, separados do que vale hoje |
| `docs/reviews/` | `docs/security/reviews/` e `docs/engineering/reviews/` | cada revisão com o seu assunto |

Nada foi apagado. `git log --follow` segue cada arquivo.

## O que ficou como estava

- **`scripts/`** continua plano, com um índice por finalidade. A CI chama `scripts/*.sh` por esse caminho, e os comandos já
  estão em guias.
- **`CLAUDE.md`** fica na raiz, onde a ferramenta o procura.

## Segunda etapa: o código por dentro

Mesmo dia. Mesmos comandos, mensagens, arquivos em disco e formato da rede. O que mudou foi onde cada parte mora.

| Antes | Depois |
|---|---|
| `network/mesh.py`, 1215 linhas | `errors`, `identity`, `meshstore`, `access`, `pairing`, `wire` e `ssh` |
| `dashboard/panel_data.py`, 1338 linhas, uma classe só | `dashboard/service/`, um arquivo por assunto |
| `dashboard/panel_actions.py`, `panel_chat.py` | `dashboard/service/actions.py`, `jobs.py` e `chat.py` |
| `dashboard/panel.py` | as conferências de segurança em `dashboard/guard.py` |
| `terminal/screen.py`, 1014 linhas, e `screen_views.py` | `screen_core`, `screen_map`, `screen_sheets`, `screen_keys`, `screen_paint`, `screen_files`, `screen_bits`, `screen_home` e `screen_details` |
| `ai/providers.py` | o contrato fica; cada adaptador vai para `ai/adapters/` |
| `ai/agents.py` | `ai/templates.py` e `ai/duty.py` |
| `work/taskqueue.py` | os tipos de tarefa em `work/kinds.py` |
| regra de negócio dentro de `modules/server.py`, `automation.py`, `node.py` e `store.py` | `host/hosting.py`, `host/sshd.py`, `ops/routines.py`, `modules/node_*.py` e `modules/store_*.py` |
| `host/always.py`, `network/mesh_help.py` | `ops/always.py`, `ai/mesh_help.py`, os grupos que podem usar o que eles usam |
| `static/panel.js`, 1136 linhas, e `panel-hub.js`, 723 | onze arquivos, o maior com 390 |

16 imports para cima viraram zero, e nenhum arquivo Python passa de 600 linhas. `tests/unit/project/test_structure.py` reprova quem
voltar atrás. Onde entra cada coisa nova está em [Como acrescentar](EXTENDING.md).
