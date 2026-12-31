#!/usr/bin/env python3
"""Testa os serviços do ryx com o runit de verdade, sem tocar nos serviços da pessoa.

Tudo acontece numa pasta temporária, com um supervisor só dela: `$PREFIX/var/service`, o sshd e o
Termux:Boot não entram. Cadastra um site em 127.0.0.1, liga, mata, espera voltar, para e remove.
Saída: 0 = passou; 1 = falhou; 3 = não rodou (falta o termux-services).
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ryx.host.services import FAILING, RUNNING, STOPPED, Runit  # noqa: E402
from ryx.modules import UserError  # noqa: E402

TOOLS = ("sv", "runsvdir", "runsv", "svlogd")


def check(ok: bool, what: str) -> None:
    if not ok:
        raise UserError(what)
    print(f"  ok: {what}", flush=True)


def wait(condition, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.3)
    return False


def answers(port: int) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/oi.txt", timeout=2) as reply:
            return reply.read() == b"oi"
    except OSError:
        return False


def exercise(unit: Runit, site: Path) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    (site / "oi.txt").write_text("oi", encoding="utf-8")
    serve = ["-m", "http.server", "--bind", "127.0.0.1", str(port)]
    unit.create("site", unit.prepare("site", [sys.executable, *serve], site), site)
    check(not unit.info("site").enabled, "serviço nasce sem ligar sozinho")
    first = unit.act("site", "start")
    check(first.state == RUNNING and wait(lambda: answers(port), 10), "liga e o site responde")
    os.kill(first.pid, signal.SIGKILL)

    def back() -> bool:
        now = unit.info("site")
        return now.state == RUNNING and now.pid != first.pid and answers(port)

    check(wait(back, 25), "morto com sinal 9, volta sozinho")
    check(bool(unit.tail("site", 5)), "o registro guarda os pedidos")
    unit.act("site", "stop")
    check(unit.info("site").state == STOPPED and not answers(port), "para de verdade")
    broken = [sys.executable, "-c", "raise SystemExit(3)"]
    unit.create("ruim", unit.prepare("ruim", broken, site), site)
    try:
        unit.act("ruim", "start")
        check(False, "programa que cai não é dado como ligado")
    except UserError as exc:
        check("não ficou de pé" in str(exc), "programa que cai é acusado")
    check(wait(lambda: unit.info("ruim").state != RUNNING, 15), "e não fica tentando")
    for name in ("site", "ruim"):
        if unit.info(name).state == FAILING:
            wait(lambda name=name: unit.info(name).state == STOPPED, 15)
        unit.remove(name)
    check(unit.names() == [], "remove o cadastro")


def main() -> int:
    missing = [tool for tool in TOOLS if shutil.which(tool) is None]
    prefix = os.environ.get("PREFIX")
    if missing or not prefix:
        print(f"RESULTADO A15-15: NOT RUN (falta {missing[0] if missing else 'PREFIX'})")
        return 3
    print("== A15-15: serviços do ryx num supervisor de teste", flush=True)
    failed = None
    with tempfile.TemporaryDirectory(prefix="ryx-servidor-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        (root / "var" / "service").mkdir(parents=True)
        (root / "bin").symlink_to(Path(prefix) / "bin")
        (root / "site").mkdir()
        unit = Runit(root)
        supervisor = subprocess.Popen(  # noqa: S603
            ["runsvdir", str(unit.root)],  # noqa: S607
            stderr=subprocess.DEVNULL,
        )
        try:
            exercise(unit, root / "site")
        except (UserError, OSError) as exc:
            failed = str(exc)
        finally:
            supervisor.send_signal(signal.SIGHUP)  # manda parar também o que ele supervisiona
            try:
                supervisor.wait(10)
            except subprocess.TimeoutExpired:
                supervisor.kill()
                supervisor.wait()
            wait(lambda: not any(unit.root.glob("*/supervise/pid")), 1)
    if failed:
        print(f"  falhou: {failed}")
    print(f"RESULTADO A15-15: {'FAIL' if failed else 'PASS'}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
