"""A tela cheia do terminal (`ryx panel --terminal`): navegar, tocar, agir e conversar.

É o mesmo painel da página, com o mesmo `Service`: ação que grava simula primeiro, mostra a
simulação e só então pede o segundo toque. Leitura e ação rodam fora da thread que desenha, e o
resultado entra pela fila `_ready`, em `tick`.
"""

from __future__ import annotations

from ryx.terminal.screen_files import Files
from ryx.terminal.screen_keys import Keys
from ryx.terminal.screen_paint import Paint
from ryx.terminal.screen_sheets import Sheets


class Screen(Files, Sheets, Keys, Paint):
    """A tela inteira. Quem usa só conhece esta classe."""
