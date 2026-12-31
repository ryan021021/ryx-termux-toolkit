# ADR-0025: Arquivos do servidor, em prateleiras

Estado: ACEITA (31/12/2026). Muda a [0012](0012-painel-local.md): estas gravações do painel não passam por um comando.

## Decisão

1. **Cinco pastas, e nada fora delas:** arquivos, agentes, respostas, projetos e apps. A config, as chaves e o resto do HOME não aparecem.
2. **Gravar só em `arquivos` e `agentes`.** As outras guardam programa, ou dado que um programa lê: quem mudasse um arquivo ali escolheria
   o que roda. Assim continua valendo que a sessão do painel não escolhe programa.
3. **Atalho (link) não é seguido**, em pedaço nenhum do caminho, e a abertura final confere de novo.
4. **Enviar vai aos pedaços para um rascunho** e só aparece inteiro. Até 4 GB, sempre deixando 512 MB livres. Nome repetido ganha um número.
5. **Baixar nunca abre no navegador.** Uma página guardada ali rodaria com a sessão do painel.
6. **Editar confere a soma do que foi aberto.** Se o arquivo mudou no meio, não grava.
7. **Apagar é mandar para a lixeira.** Apagar de vez é uma ação à parte, com confirmação.
