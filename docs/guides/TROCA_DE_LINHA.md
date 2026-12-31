# Trocar o aparelho da linha antiga para esta

O ryx teve duas linhas que se separaram: a antiga, que só existia num computador e roda no aparelho de uso diário, e a do
repositório. Esta é a união das duas. Feita no A15 em 31/12/2026, no commit `2b4ca57`, pelo caminho
[sem cortar o par antigo](#sem-cortar-o-par-antigo): PASS na troca e, numa cópia dos dados, na volta. Parear de novo
(passos 4 e 5): NOT RUN.

## O que muda no aparelho

- `~/.config/ryx/colab.json` continua valendo. No próximo `ryx ai colab-set --apply --yes` ele passa para
  `~/.local/state/ryx/colab.json`, com permissão 0600.
- **O mesh precisa ser refeito.** As duas linhas usam a mesma pasta, `~/.local/state/ryx/mesh`, com formatos diferentes. Esta
  recusa o arquivo antigo com um erro claro em vez de adivinhar.
- Config, fila, serviços do runit e backups seguem como estão.

## Passos

1. `ryx backup create --apply`, ainda com a versão antiga.
2. Guarde o mesh antigo ao lado: `mv ~/.local/state/ryx/mesh ~/.local/state/ryx/mesh.antigo`.
3. Troque o código e rode `ryx doctor`.
4. `ryx node init --apply` e pareie de novo cada aparelho ([guia](TESTE_EM_CASA.md)).
5. Só depois de o par responder, tire do `~/.ssh/authorized_keys` a linha antiga, a que termina em `ryx-peer:`.

Para voltar: ponha o código antigo e devolva a pasta `mesh.antigo` ao lugar.

## Sem cortar o par antigo

A linha antiga do `authorized_keys` chama `ryx node rpc --peer ID`, sem `--key`, e esta versão a recusa. Para o par antigo
continuar atendido até você parear de novo:

1. Ponha esta versão numa pasta própria e deixe a do código antigo onde está.
2. Copie `~/.local/state/ryx` para `~/.local/state/ryx-antigo/ryx` e só então tire a pasta `mesh` do lugar original.
3. No comando `ryx`, mande só o `node rpc` sem `--key` para o código antigo, com
   `XDG_STATE_HOME=$HOME/.local/state/ryx-antigo`. Todo o resto vai para esta versão.
4. No mesmo comando, defina `RYX_RESOURCES` com a pasta desta versão: sem isso, os modelos de shell antigos de
   `~/.local/share/ryx` são achados primeiro.

O par antigo segue com as permissões que já tinha, nem mais nem menos. Depois de parear de novo, tire a linha antiga, o
desvio e a pasta.

## O que ficou de fora, e por quê

| Da linha antiga | Motivo |
|---|---|
| `ryx changes` e `ryx rollback` | nenhum comando registrava mudança, então não havia o que desfazer |
| mesh antigo, `node resources`, `node health` e `node run` | aqui há pareamento com impressão digital, liberação por tipo e fila com repetição segura; `ryx node call ID status` e `ryx scheduler` cobrem os dois primeiros. Comando livre em outro nó não volta: é porta aberta |
| `ryx ai colab-status` | `ryx ai status` já responde |
| `COLAB_LLM_*` e `--token` | token em argumento aparece na lista de processos e no histórico |
| modelos escritos no código | o modelo vem do servidor, ou de `--model` |
