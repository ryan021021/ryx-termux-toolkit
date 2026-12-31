# ADR-0026: Projetos seus no ar, com volta automática

Estado: ACEITA (31/12/2026).

## Decisão

1. **Origem:** uma pasta do aparelho ou um repositório `https://`, sem senha no endereço. Outros protocolos do git ficam fechados.
2. **O tipo sai dos arquivos:** `Procfile`, `package.json` com `start`, um arquivo de entrada em Python ou Node.js, ou um `index.html`.
3. **Cada publicação é uma pasta nova**, com as dependências dela. Ficam três versões.
4. **Só vale se ficar de pé.** Site precisa responder na porta; o que não dá para saber precisa continuar rodando. Senão, a versão
   anterior volta e o erro é dito.
5. **Projeto novo de uma pasta ou endereço direto só entra pelo terminal.** O painel atualiza, volta, remove e, desde a
   [ADR-0028](0028-git-pelo-painel.md), põe no ar um repositório já baixado.
6. **Variáveis em arquivo privado (0600)**, digitadas sem aparecer. O painel mostra só os nomes. `PORT` e `HOST` são do ryx.

## Limites

- Instalar e rodar um projeto é rodar código dele, com as permissões do Termux e sem isolamento.
- `HOST=127.0.0.1` é um pedido: o programa pode ignorar e escutar na rede.
- Pacote que precisa compilar pode não instalar no Android. O erro do `pip` ou do `npm` é mostrado.
- Testado com programas de verdade em Python no Ubuntu. `npm` e `git clone` num aparelho: NOT VERIFIED.
