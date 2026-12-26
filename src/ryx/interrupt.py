"""Fechar o Termux ou encerrar o ryx vira uma exceção, para a limpeza rodar.

Sem isto, SIGHUP (terminal fechado) e SIGTERM matam o Python na hora, sem passar pelos `finally`.
O sinal 9 não tem conserto aqui: para ele valem a trava do kernel e o prazo (lease) da tarefa.
"""

from __future__ import annotations

import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager

NAMES = ("SIGTERM", "SIGHUP")  # no Windows não existe SIGHUP


class Interrupted(KeyboardInterrupt):
    def __init__(self, signum: int) -> None:
        super().__init__(signum)
        self.signum = signum


@contextmanager
def graceful() -> Iterator[None]:
    """Instala os tratadores e devolve os anteriores na saída. Só age na thread principal."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    numbers = [getattr(signal, name) for name in NAMES if hasattr(signal, name)]
    # Quem começou com o sinal ignorado (nohup) continua ignorando.
    previous = {n: signal.getsignal(n) for n in numbers if signal.getsignal(n) == signal.SIG_DFL}

    def stop(signum: int, _frame: object) -> None:
        for number in previous:
            signal.signal(number, signal.SIG_IGN)  # um segundo sinal não corta a limpeza
        raise Interrupted(signum)

    for number in previous:
        signal.signal(number, stop)
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
