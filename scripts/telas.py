"""Fotografa o painel com um celular de exemplo, para o README: `assets/telas/`.

    python scripts/telas.py

Para quem mantém o projeto: precisa do Edge (ou Chrome) e do Pillow (`pip install pillow`). A página
é a de verdade; os números são inventados aqui, e o README diz isso. Nada é lido deste computador
nem de um celular.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "assets" / "telas"
SHOTS = {  # nome: (seção, largura, altura)
    "inicio-celular": ("inicio", 500, 1000),
    "loja-celular": ("loja", 500, 1000),
    "rede-celular": ("mesh", 500, 1000),
    "inicio-computador": ("inicio", 1280, 800),
}
DAY = 86_400
UP = ("sftpgo", "gotify", "node-red", "syncthing", "painel", "guarda", "sshd")


def browser() -> str:
    spots = [shutil.which(x) for x in ("msedge", "google-chrome", "chromium", "chrome")]
    for root in ("ProgramFiles", "ProgramFiles(x86)"):
        base = Path(os.environ.get(root, ""))
        spots += [str(base / "Microsoft/Edge/Application/msedge.exe")]
        spots += [str(base / "Google/Chrome/Application/chrome.exe")]
    found = next((x for x in spots if x and Path(x).is_file()), None)
    if found is None:
        raise SystemExit("erro: não achei o Edge nem o Chrome")
    return found


def example(found: dict[str, Any]) -> dict[str, Any]:
    """Troca o que foi lido deste computador pelo celular de exemplo."""
    services = [
        {"name": name, "state": "RUNNING", "enabled": True, "pid": 100 + at, "seconds": 9 * DAY,
         "managed": True, "detail": "", "warnings": {}}
        for at, name in enumerate(UP)
    ]  # fmt: skip
    peers = [
        {"id": char * 16, "name": name, "state": "AUTHORIZED", "fingerprint": "SHA256:exemplo",
         "address": f"192.0.2.{20 + at}", "presence": presence, "seen_seconds_ago": 30,
         "grants": [], "powers": powers, "via": None, "enters": True}
        for at, (char, name, presence, powers) in enumerate((
            ("a", "celular-da-sala", "ONLINE", ["responder"]),
            ("b", "tablet-antigo", "ONLINE", []),
            ("c", "computador", None, ["painel"]),
        ))
    ]  # fmt: skip
    ok = {"status": "ok"}
    found.update(
        is_termux=True,
        system="Linux",
        phone={**ok, "name": "Celular de exemplo", "chip": "", "android": "14", "checks": []},
        node={**ok, "profile": "phone", "mobile": True, "mem_available_mb": 2410,
              "mem_total_mb": 5700, "disk_free_mb": 91_000, "battery_percent": 88,
              "charging": True, "temperature_c": 29.0, "open_tasks": 0},
        server={**ok, "supported": True, "installed": True, "supervisor": True,
                "services": services, "uptime_s": 12 * DAY, "load_percent": 14, "cores": 8,
                "disk_total_mb": 128_000, "address": "192.0.2.10", "mobile_only": False,
                "user": "u0_a100", "ssh_port": 8022, "boot": True, "tip": None,
                "always": {"checks": [], "guard": {
                    "alive": True,
                    "day": {"since": time.time() - DAY, "percent": 100.0, "gaps": []},
                    "week": {"since": time.time() - 7 * DAY, "percent": 99.9, "gaps": []},
                    "events": []}}},
        mesh={**ok, "node_id": "3f9a1c7e5b2d8046", "fingerprint": "SHA256:exemplo", "peers": peers,
              "waiting": []},
        health={**ok, "measured_at": "", "result": "OK", "node_state": "HEALTHY",
                "severity": "ok", "checks": [], "capabilities": []},
        backups={**ok, "items": []},
    )  # fmt: skip
    found["hub"] = {
        **found["hub"], "agents": 2, "agents_on": 2, "bots": 1,
        "crew": [{"name": "resumo-do-dia", "on": True}, {"name": "vigia-de-site", "on": True}],
        "personas": [{"name": "atendente", "on": True}],
    }  # fmt: skip
    return found


def main() -> int:
    from PIL import Image

    tool = browser()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as raw:
        home = Path(raw)
        for name in ("RYX_HOME", "HOME", "USERPROFILE"):
            os.environ[name] = raw
        sys.path.insert(0, str(REPO / "src"))
        from ryx.core.logger import get_logger
        from ryx.core.paths import resolve_paths
        from ryx.core.platform import detect
        from ryx.core.registry import Context
        from ryx.core.settings import load_settings
        from ryx.dashboard.panel import PanelServer
        from ryx.dashboard.service import Service
        from ryx.shop import store

        class Example(Service):
            def snapshot(self) -> dict[str, Any]:
                return example(super().snapshot())

            def _states(self, _ctx: Context, _flags: object) -> dict[str, str]:
                return dict.fromkeys(UP, "RUNNING")

        store.Store.installed = lambda _self: {"sftpgo", "gotify", "syncthing", "ffmpeg", "caddy"}
        store.Store.updates = lambda _self: store.Change((), (), (), ())
        real = shutil.which
        shutil.which = lambda name, *a, **k: real(name, *a, **k) or f"/bin/{name}"
        paths = resolve_paths(os.environ)
        config, _, _ = load_settings(paths, os.environ)
        ctx = Context(paths, config, get_logger("ERROR", None), detect(os.environ), print, None)
        OUT.mkdir(parents=True, exist_ok=True)
        with PanelServer(Example(ctx), 0, invited=lambda _token: True) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            for name, (section, width, height) in SHOTS.items():
                shot = home / f"{name}.png"
                subprocess.run(  # noqa: S603
                    [tool, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                     f"--user-data-dir={home / name}", f"--window-size={width},{height}",
                     "--force-device-scale-factor=2", "--virtual-time-budget=9000",
                     f"--screenshot={shot}", f"{server.origin}/?token=exemplo#{section}"],
                    capture_output=True, timeout=60, check=False,
                )  # fmt: skip
                if not shot.is_file():
                    raise SystemExit(f"erro: o navegador não fotografou {name}")
                image = Image.open(io.BytesIO(shot.read_bytes())).convert("RGB")
                image.save(OUT / f"{name}.jpg", quality=82, optimize=True, progressive=True)
                print(name, image.size, (OUT / f"{name}.jpg").stat().st_size // 1024, "KB")
            server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
