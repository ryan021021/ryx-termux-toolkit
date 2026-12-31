# Política de segurança

## Versões com correção

O projeto está em `0.1.x` (experimental). Só a versão mais recente recebe correção.

## Como reportar uma vulnerabilidade

**Não abra issue pública.** Use o relato privado de vulnerabilidade do GitHub
(aba *Security* → *Report a vulnerability*) neste repositório. Se o botão não aparecer, abra uma issue só
pedindo um canal privado, **sem nenhum detalhe da falha**, e espere a resposta. Inclua no relato:

- versão (`ryx --version`) e sistema (`ryx info`);
- passos mínimos para reproduzir e o impacto que você enxerga;
- se possível, uma sugestão de correção.

Metas: confirmar o recebimento em até 7 dias e dar um parecer em até 30 dias. É um projeto de uma pessoa só;
prazos podem escorregar, mas você será avisado.

## O que está no escopo

- Escrita fora da pasta de destino (restauração de backup, bloco do shell).
- Injeção de comando via argumento, config, nome de pacote/serviço/tema ou manifesto.
- Vazamento de segredo em saída, log ou backup.
- Permissões de arquivo frouxas (estado e backups devem ficar em `0600`).
- Entrar na rede de celulares sem a aprovação da pessoa, ou fazer num aparelho mais do que ele liberou.
- Abrir o painel de fora do aparelho sem a permissão, ou continuar nele depois de ela ser tirada.
- App Android: outro app ou página usando a ponte dele com o Termux.

Fora do escopo: ataque que já exige root no aparelho; problema do próprio Termux ou do `pkg`.

## Garantias de projeto (e como são testadas)

| Garantia | Teste |
|---|---|
| Nada grava sem `--apply`; ação sensível exige `--yes` | `tests/unit/core/test_permissions.py`, `tests/integration/test_cli.py` |
| Restauração nunca escreve fora do destino, nem com backup forjado | `tests/security/test_hostile_backup.py` |
| Sem `eval`/`exec`/`os.system`/`shell=True`; só biblioteca padrão | `tests/security/test_static_scan.py` |
| Chave de API nunca aparece em saída ou log | `tests/security/test_cli_injection.py`, `tests/unit/core/test_logger.py` |
| Argumentos hostis viram erro claro, não execução | `tests/security/test_cli_injection.py` |
| De outro aparelho, o painel só abre pelo SSH, com permissão, e cai quando ela sai | `tests/integration/test_mesh_ssh.py`, `tests/security/test_panel_http.py` |
| 18 proteções (gravação, backup, arquivos, mesh, painel, IA, segredos) são estragadas de propósito, e a bateria tem que perceber | `scripts/prova.py --sabotar` |

Veja o modelo completo em [docs/security/SECURITY.md](docs/security/SECURITY.md).
