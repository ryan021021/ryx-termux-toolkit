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
- **Arquivos grandes** (`panel_data.py`, `mesh.py`, `screen.py`, `panel.js`): dividir é mudar código, não pasta.
- **Imports para cima**: 16, anotados no [mapa de dependências](../architecture/DEPENDENCY_MAP.md).
