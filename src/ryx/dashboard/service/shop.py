"""A loja, os projetos e os repositórios."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from ryx.core.outcome import UserError
from ryx.dashboard.service import readings
from ryx.dashboard.service.base import Base
from ryx.dashboard.service.readings import Section
from ryx.host import appdata, projects, upkeep
from ryx.shop import outside, repos, sources, store


class Shop(Base):
    def store_state(self) -> Section:
        ctx, flags = self._module("store")
        installed, late = store.Store().installed(), store.programs(ctx.paths)
        if installed is not None:
            installed |= set(late)
        ports = store.ports(ctx.paths)
        states = self._states(ctx, flags)
        items = store.overview(installed, states, late, ports)
        ready = shutil.which("pkg") is not None
        return readings.clean(
            {
                "items": items,
                "kits": store.kits(installed, states),
                "ready": ready,
                "auto": upkeep.nightly(ctx.paths, upkeep.UPDATE)["on"],
            }
        )

    def store_info(self, name: str) -> Section:
        ctx, _flags = self._module("store")
        app = store.CATALOGUE.get(name) or store.by_package(name)
        if app is not None and app.outside:
            item = app.outside
            found: dict[str, Any] = {
                "version": item.version, "about": app.about, "keeper": None, "site": item.site,
                "mb": app.mb, "download_mb": None, "depends": [], "tried": item.day,
            }  # fmt: skip
        else:
            found = store.Store().info(store.package_name(name))
        if app is not None and app.web is not None:
            found["data"] = {
                **appdata.overview(ctx.paths, app.id),
                "secret": (appdata.data(ctx.paths, app.id) / store.SECRET).is_file(),
            }
        return readings.clean(found)

    def store_updates(self) -> Section:
        """Monta a atualização sem baixar nada. Fica guardada um tempo: o apt demora no celular."""
        ctx, _flags = self._module("store")

        def read() -> Section:
            found = store.Store().updates()
            rows = [{"name": n, "from": a, "to": b} for n, a, b in found.versions]
            for app_id, why in store.programs(ctx.paths).items():
                if why:
                    app = store.CATALOGUE[app_id]
                    new = app.outside.version if app.outside else None
                    old = outside.version(ctx.paths, app_id)
                    rows.append({"name": app.name, "from": old, "to": new})
            return {"items": rows, "adds": list(found.adds), "drops": list(found.drops)}

        return readings.clean(self._cached("updates", read))

    def store_search(
        self, text: str, source: str = "", subject: str = "", page: str = ""
    ) -> Section:
        """Navega ou procura na lista que o aparelho já baixou: não abre conexão."""
        self._module("store")
        text, shop, prefix = text.strip(), store.Store(), Path(store.prefix())
        if text and not store.QUERY_RE.fullmatch(text):
            raise UserError("busque por letras, números, espaço, +, . ou -")
        if source and source not in sources.CATALOGUE:
            raise UserError("fonte desconhecida")
        everything = sources.packages(prefix)
        if not everything:  # sem a lista em texto, só o apt sabe procurar
            rows = shop.search(text) if text else []
            everything = [sources.Package(name, about, None, "termux", "") for name, about in rows]
        at = int(page) if page.isascii() and page.isdecimal() and len(page) < 5 else 0
        found, have = sources.browse(everything, text, source, subject, at), shop.installed()
        found["items"] = [
            {
                "id": item.name,
                "about": item.about,
                "mb": item.mb,
                "from": sources.CATALOGUE[item.source].name,
                "installed": None if have is None else item.name in have,
            }
            for item in found["items"]
        ]
        return readings.clean({**found, "page": at, "sources": sources.overview(prefix)})

    def projects_state(self) -> Section:
        ctx, flags = self._module("projects")
        states = self._states(ctx, flags)
        items = [
            {
                **x,
                "state": states.get(x["service"]),
                # `localhost`, e não 127.0.0.1: o projeto aberto não recebe o cookie do painel.
                "url": f"http://localhost:{x['port']}" if x["web"] else None,
            }
            for x in projects.overview(ctx.paths)
        ]
        return readings.clean({"items": items, "folder": str(ctx.paths.home / "ryx-projetos"),
                      "clones": repos.overview(ctx.paths)})  # fmt: skip

    def repo_search(self, text: str) -> Section:
        """Pergunta ao GitHub. Só quando a pessoa toca em buscar."""
        ctx, _flags = self._module("projects")
        have = {item["source"] for item in repos.overview(ctx.paths)}
        return readings.clean(
            {"items": [{**x, "have": x["url"] in have} for x in repos.search(text)]}
        )
