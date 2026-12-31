# Mapa de dependências

Tirado dos imports reais. `tests/unit/project/test_structure.py` confere a ordem a cada execução.

```mermaid
flowchart BT
  core["core: base"]
  work["work: fila e agendador"] --> core
  network["network: rede de aparelhos"] --> work
  host["host: servidor"] --> network
  shop["shop: loja"] --> host
  ai["ai: contas, agentes e bots"] --> shop
  dashboard["dashboard: painel"] --> ai
  terminal["terminal: painel no terminal"] --> dashboard
  desktop["desktop: programa do PC"] --> network
  modules["modules: comandos"] --> terminal
  modules --> desktop
  cli["cli.py"] --> modules
```

A seta quer dizer "pode usar", e vale também para tudo o que vem abaixo. O grupo de cima usa o de baixo, nunca o contrário.

## Exceções

Estes arquivos ainda usam um grupo de cima. Mudar isso exige mexer no código, e não só na pasta; por isso ficaram anotados.
A lista só pode diminuir: import novo para cima reprova o teste.

| Arquivo | Usa | Por quê |
|---|---|---|
| `core/config.py` | `work` | valida o perfil com os nomes do agendador |
| `work/taskqueue.py` | `network` | confere o que saiu para outro aparelho |
| `network/fleet.py`, `network/joining.py` | `host`, `modules` | mostram serviços do par e preparam o `sshd` |
| `network/mesh_help.py` | `ai` | um aparelho pensa pelo outro (ADR-0021) |
| `host/always.py`, `host/guard.py`, `host/files.py` | `ai`, `shop`, `modules` | o vigia confere tudo o que fica no ar (ADR-0024) |
| `ai/bot.py` | `dashboard`, `modules` | o bot de controle lê o mesmo que o painel (ADR-0015) |
| `dashboard/panel_actions.py`, `panel_chat.py`, `panel_data.py` | `modules` | o painel chama as funções dos comandos |

De fora do Python só entram ferramentas do aparelho (`ssh`, `git`, `apt`, `sv`), chamadas com lista de argumentos. Dependência de
pacote em execução: nenhuma (ADR-0001).
