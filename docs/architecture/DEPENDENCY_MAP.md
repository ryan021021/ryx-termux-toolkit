# Mapa de dependências

Tirado dos imports reais. `tests/unit/project/test_structure.py` confere a ordem a cada execução.

```mermaid
flowchart BT
  core["core: base"]
  work["work: fila e agendador"] --> core
  host["host: servidor"] --> work
  network["network: rede de aparelhos"] --> host
  shop["shop: loja"] --> host
  ai["ai: contas, agentes e bots"] --> network
  ops["ops: vigia, diagnóstico e rotinas"] --> ai
  ops --> shop
  dashboard["dashboard: painel"] --> ops
  terminal["terminal: painel no terminal"] --> dashboard
  desktop["desktop: programa do PC"] --> network
  modules["modules: comandos"] --> terminal
  modules --> desktop
  cli["cli.py"] --> modules
```

A seta quer dizer "pode usar", e vale também para tudo o que vem abaixo. O grupo de cima usa o de baixo, nunca o contrário.
**Não há exceção:** import para cima ou em círculo reprova o teste.

Quando a base precisa de algo de cima, quem é de cima entrega. O programa do PC recebe o `main` da CLI pronto, e a leitura das
mensagens da rede recebe de `mesh_tasks.handlers` as funções que atendem cada uma.

De fora do Python só entram ferramentas do aparelho (`ssh`, `git`, `apt`, `sv`), chamadas com lista de argumentos. Dependência de
pacote em execução: nenhuma (ADR-0001).
