"""A imagem de fundo do painel."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from ryx.core.outcome import UserError
from ryx.dashboard.service import readings
from ryx.dashboard.service.base import Base

MAX_BACKGROUND_BYTES = 4 * 1024 * 1024
DEFAULT_BACKGROUND = Path(__file__).parents[2] / "static" / "fundo.webp"


class Wallpaper(Base):
    def _backgrounds(self) -> list[Path]:
        folder = self.ctx.paths.config_dir
        return [folder / f"painel-fundo.{kind}" for kind in ("webp", "jpg", "png")]

    def background(self) -> tuple[bytes, str] | None:
        """A imagem que a pessoa escolheu, se for mesmo uma imagem; senão, o Kraken do ryx."""
        for path in (*self._backgrounds(), DEFAULT_BACKGROUND):
            try:
                if not path.is_file() or path.stat().st_size > MAX_BACKGROUND_BYTES:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            kind = readings.image_kind(data)
            if kind:
                return data, kind[1]
        return None

    def set_background(self, data: bytes) -> None:
        kind = readings.image_kind(data)
        if kind is None:
            raise UserError("mande uma imagem PNG, JPEG ou WebP")
        folder = self.ctx.paths.config_dir
        with self._acting:
            folder.mkdir(parents=True, exist_ok=True)
            handle, name = tempfile.mkstemp(prefix=".painel-fundo", dir=folder)
            try:
                with os.fdopen(handle, "wb") as file:
                    file.write(data)
                target = folder / f"painel-fundo.{kind[0]}"
                os.replace(name, target)
            except BaseException:
                Path(name).unlink(missing_ok=True)
                raise
            for path in self._backgrounds():
                if path != target:
                    path.unlink(missing_ok=True)

    def clear_background(self) -> None:
        with self._acting:
            for path in self._backgrounds():
                path.unlink(missing_ok=True)
