"""Juntar outro aparelho à rede pela tela."""

from __future__ import annotations

from ryx.dashboard.service import readings
from ryx.dashboard.service.base import Base
from ryx.dashboard.service.readings import Section
from ryx.network import joining


class Fleet(Base):
    def _join(self) -> joining.Joining:
        ctx, _flags = self._module("node")
        with self._entering:
            if self._joining is None:
                self._joining = joining.Joining(ctx)
            return self._joining

    def mesh_invite(self) -> Section:
        """Abre um convite na rede. O código só existe na memória e só vai para esta sessão."""
        return readings.clean(self._join().show())

    def mesh_answer(self, word: str) -> Section:
        return readings.clean(self._join().answer(word))

    def mesh_enter(self, code: str) -> Section:
        return readings.clean(self._join().enter(code))

    def mesh_scan(self, code: str) -> Section:
        """O código da tela do computador, lido pela câmera ou digitado."""
        return readings.clean(self._join().scan(code))

    def mesh_join(self) -> Section:
        return readings.clean(self._join().state())
