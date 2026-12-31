"""As seções do terminal: nome, desenho e grupo.

Seção nova: uma linha em `TABS` e a conta em `GROUPS`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from ryx.terminal import screen_home
from ryx.terminal import screen_hub as hub
from ryx.terminal import screen_more as more
from ryx.terminal import screen_views as views
from ryx.terminal.term import Line

if TYPE_CHECKING:
    from ryx.terminal.screen import Screen

Draw = Callable[["Screen", int, int], list[Line]]
TABS: tuple[tuple[str, Draw], ...] = (
    ("Início", screen_home.home),
    ("Serviços", views.services),
    ("Sempre ligado", more.always),
    ("Projetos", more.projects),
    ("Arquivos", more.files),
    ("Processos", views.processes),
    ("Loja", hub.shop),
    ("Contas", more.accounts),
    ("Agentes", hub.crew),
    ("Bots", hub.bots),
    ("Conversa", views.talk),
    ("Aparelhos", views.mesh),
    ("Tarefas", views.tasks),
    ("Checagens", views.system),
    ("Registro", views.log),
    ("Ações", views.actions),
)
GROUPS = (  # nome e quantas seções, na ordem de `TABS`; os mesmos da página
    ("Início", 1),
    ("Servidor", 5),
    ("Loja", 1),
    ("IA", 4),
    ("Rede", 2),
    ("Sistema", 3),
)
NAMES = tuple(name for name, _draw in TABS)
TALK, FIND, LOG = (NAMES.index(name) for name in ("Conversa", "Ações", "Registro"))
HUB = {  # seção e onde a leitura fica
    "Loja": "shop",
    "Contas": "accounts",
    "Agentes": "crew",
    "Bots": "bots",
    "Projetos": "projects",
    "Arquivos": "files",
}
ORDER = {
    "start": "Ligar",
    "stop": "Parar",
    "restart": "Religar",
    "enable": "Ligar sozinho:",
    "disable": "Não ligar mais sozinho:",
}
