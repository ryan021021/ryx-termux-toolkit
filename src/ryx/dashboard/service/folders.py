"""As pastas que a pessoa abre pelo painel."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ryx.core.paths import Paths
from ryx.dashboard.service import readings
from ryx.dashboard.service.base import Base
from ryx.dashboard.service.readings import Section
from ryx.host import files


class Folders(Base):
    def _files(self) -> Paths:
        return self._module("files")[0].paths

    def files_state(self) -> Section:
        return readings.clean(files.overview(self._files()))

    def files_list(self, shelf: str, path: str) -> Section:
        return files.listing(self._files(), shelf, path)

    def files_read(self, shelf: str, path: str) -> Section:
        """O texto vai como está: mascarar aqui gravaria a máscara por cima do original."""
        return files.read_text(self._files(), shelf, path)

    def files_open(self, shelf: str, path: str) -> tuple[Any, int, str]:
        return files.download(self._files(), shelf, path)

    def files_receive(
        self, shelf: str, path: str, size: int, read: Callable[[int], bytes]
    ) -> Section:
        return files.receive(self._files(), shelf, path, size, read)

    def files_save(self, shelf: str, path: str, text: str, base: str) -> Section:
        return files.save_text(self._files(), shelf, path, text, base)

    def files_make(self, shelf: str, path: str) -> Section:
        files.make_folder(self._files(), shelf, path)
        return {"done": True}

    def files_move(self, shelf: str, path: str, target: str) -> Section:
        files.move(self._files(), shelf, path, target)
        return {"done": True}

    def files_trash(self, shelf: str, path: str) -> Section:
        return {"id": files.trash(self._files(), shelf, path)}

    def files_restore(self, shelf: str, ident: str) -> Section:
        return {"path": files.restore(self._files(), shelf, ident)}
