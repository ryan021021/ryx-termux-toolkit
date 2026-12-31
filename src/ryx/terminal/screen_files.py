"""Abrir pasta e arquivo, a lixeira e a busca da loja."""

from __future__ import annotations

from typing import Any

from ryx.dashboard.service import readings
from ryx.terminal import screen_more as more
from ryx.terminal.screen_core import Core


class Files(Core):
    def open_folder(self, shelf: str, path: str) -> None:
        if (shelf, path) != self.where:
            self.hub.pop("folder", None)
        self.where = (shelf, path)

        def then(found: dict[str, Any]) -> None:
            if (shelf, path) == self.where:  # a resposta de uma pasta que já ficou para trás
                self.hub["folder"] = {"status": "ok", **found}

        def fail(error: str) -> None:
            if (shelf, path) == self.where:
                self.hub["folder"] = {"status": "error", "detail": error}

        def read() -> dict[str, Any]:
            return self.service.files_list(shelf, path)

        self.call(f"folder {shelf}/{path}", read, then, fail)

    def open_file(self, shelf: str, path: str) -> None:
        self.hub.pop("file", None)
        self.open(path, lambda columns: more.file_sheet(self, shelf, path, columns))

        def read() -> dict[str, Any]:
            return {"text": readings.clean_text(self.service.files_read(shelf, path)["text"])}

        self._read("file", read)

    def trash_file(self, shelf: str, path: str) -> None:
        def then(_found: object) -> None:
            self.back()
            self.say("Foi para a lixeira. Dá para devolver.")
            self._load_hub()

        self.call("trash", lambda: self.service.files_trash(shelf, path), then)

    def restore_file(self, shelf: str, ident: str) -> None:
        def then(_found: object) -> None:
            self.say("Devolvido.")
            self._load_hub()

        self.call("restore", lambda: self.service.files_restore(shelf, ident), then)

    def search_shop(self) -> None:
        asked = self.texts.get("shop", "").strip()
        self.typing = ""

        def then(found: dict[str, Any]) -> None:
            self.hub["packages"] = {"status": "ok", "asked": asked, **found}

        def fail(error: str) -> None:
            self.hub["packages"] = {"status": "error", "asked": asked, "detail": error}

        self.call("packages", lambda: self.service.store_search(asked), then, fail)
