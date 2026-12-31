"""O que o painel mostra e o que ele faz, uma parte por assunto (ADR-0012 e ADR-0014).

Usado pela página, pela tela do terminal e pelo bot de controle: cancelar tarefa, mandar em serviço
já cadastrado, rodar uma ação da lista de `actions` e conversar com a IA. Cadastrar programa novo só
pela CLI. Assunto novo é um arquivo novo aqui, com uma classe que herda de `Base`, e o nome dela em
`Service`.

- Cada seção vem da mesma função que o comando da CLI usa. O que não foi medido sai como `None`, e a
  tela escreve "desconhecido".
- Abrir o painel não chama par pela rede nem modelo de IA; só uma ação ou pergunta da pessoa chama.
  Presença é a última resposta já anotada, e o adaptador que só dá para conferir abrindo conexão ou
  processo fica desconhecido.
- Config e módulos são relidos a cada pedido, como a CLI faz: módulo desligado ou config inválida
  fecham a seção e a ação, como fecham o comando.
- Todo texto que sai passa por `clean`: sem segredo conhecido, sem caractere de controle.
"""

from __future__ import annotations

from ryx.dashboard.service.accounts import Accounts
from ryx.dashboard.service.fleet import Fleet
from ryx.dashboard.service.folders import Folders
from ryx.dashboard.service.helpers import Helpers
from ryx.dashboard.service.orders import Orders
from ryx.dashboard.service.overview import Overview
from ryx.dashboard.service.shop import Shop
from ryx.dashboard.service.wallpaper import Wallpaper


class Service(Overview, Orders, Shop, Folders, Accounts, Helpers, Fleet, Wallpaper):
    """Junta as partes e guarda a permissão da CLI. Usado por várias threads."""
