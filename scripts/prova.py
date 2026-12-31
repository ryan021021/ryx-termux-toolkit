"""Bateria de casos sorteados com falha provocada: milhares por rodada, sempre repetíveis.

    python scripts/prova.py               todas as áreas, em paralelo
    python scripts/prova.py --vezes 5     cinco vezes mais casos
    python scripts/prova.py --sabotar     estraga cada proteção e exige que a bateria perceba
    python scripts/prova.py --area fila --semente 7 --caso 31     repete um caso só

Os testes de `tests/` conferem o que alguém pensou. Aqui o sorteio procura o que ninguém pensou. O
número contado é o de casos que rodaram de verdade; área que não chega ao fim conta como falha.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "src")]
LIMIT_S = 900
MARK = "RESULTADO "


def one_area(
    name: str, seed: int, times: float, only: int | None, sabotage: bool
) -> dict[str, Any]:
    """Roda uma área neste processo. Cada caso tem a própria semente: dá para repetir só ele."""
    import contextlib

    from tests.prova import AREAS

    kind = AREAS[name]
    total = max(1, round(kind.total * times))
    done, failure = 0, None
    started = time.monotonic()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        area = kind(Path(folder))
        try:
            with kind.sabotage() if sabotage else contextlib.nullcontext():
                for number in range(total) if only is None else [only]:
                    try:
                        area.case(random.Random(f"{seed}:{name}:{number}"))  # noqa: S311
                    except Exception as exc:
                        lines = traceback.format_exception(exc)
                        failure = {"caso": number, "erro": "".join(lines[-6:])[-2500:]}
                        break
                    done += 1
        finally:
            area.close()
    return {"area": name, "casos": done, "pedidos": total if only is None else 1,
            "falha": failure, "segundos": round(time.monotonic() - started, 1)}  # fmt: skip


def launch(name: str, given: argparse.Namespace) -> dict[str, Any]:
    argv = [sys.executable, __file__, "--area", name, "--semente", str(given.semente),
            "--vezes", str(given.vezes), "--filho"]  # fmt: skip
    argv += ["--sabotar"] if given.sabotar else []
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        found = subprocess.run(  # noqa: S603
            argv, env=env, cwd=REPO, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=LIMIT_S,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        why = f"passou de {LIMIT_S} s"
        return {"area": name, "casos": 0, "pedidos": 1, "segundos": LIMIT_S,
                "falha": {"caso": None, "erro": why}}  # fmt: skip
    for line in found.stdout.splitlines():
        if line.startswith(MARK):
            return dict(json.loads(line.removeprefix(MARK)))
    why = (found.stderr or found.stdout)[-2500:] or f"saída {found.returncode} sem resultado"
    return {"area": name, "casos": 0, "pedidos": 1, "segundos": 0.0,
            "falha": {"caso": None, "erro": why}}  # fmt: skip


def main() -> int:
    from tests.prova import AREAS

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--area", action="append", choices=list(AREAS))
    parser.add_argument("--semente", type=int, default=1)
    parser.add_argument("--vezes", type=float, default=1.0)
    parser.add_argument("--caso", type=int)
    parser.add_argument("--sabotar", action="store_true")
    parser.add_argument("--processos", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--filho", action="store_true", help=argparse.SUPPRESS)
    given = parser.parse_args()
    if given.filho or given.caso is not None:
        found = one_area(given.area[0], given.semente, given.vezes, given.caso, given.sabotar)
        print(MARK + json.dumps(found, ensure_ascii=False))
        if not given.filho and found["falha"]:
            print(found["falha"]["erro"])
        return int(bool(found["falha"]))

    started = time.monotonic()
    names = given.area or list(AREAS)
    cases = bad = 0
    with ThreadPoolExecutor(given.processos) as pool:
        for found in pool.map(lambda name: launch(name, given), names):
            name, failure = found["area"], found["falha"]
            cases += found["casos"]
            real = failure is not None and failure["caso"] is not None
            good = real if given.sabotar else failure is None and found["casos"] == found["pedidos"]
            bad += not good
            word = "PASS" if good else "FAIL"
            note = AREAS[name].about
            if given.sabotar:
                last = failure["erro"].strip().splitlines()[-1] if real else ""
                note = f"caso {failure['caso']}: {last}" if real else "NÃO percebeu a sabotagem"
            line = f"{word}  {name:<11}{found['casos']:>7} casos {found['segundos']:>6} s  {note}"
            print(line, flush=True)
            if failure and not (given.sabotar and real):
                print(f"      semente {given.semente}, caso {failure['caso']}\n{failure['erro']}")
    what = "proteções estragadas" if given.sabotar else "áreas"
    end = "FALHOU" if bad else "PASSOU"
    print(f"{end}: {len(names) - bad} de {len(names)} {what}, {cases} casos, "
          f"semente {given.semente}, {time.monotonic() - started:.0f} s")  # fmt: skip
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())
