#!/usr/bin/env python3
"""Suíte inteira em paralelo: N processos `python -m unittest`, com o resultado somado.

Uso: python scripts/suite.py [-j N]   (padrão: um processo por núcleo)

Cada módulo roda inteiro num só processo, então a ordem e o setUpClass de dentro dele não mudam.
Em celular, use poucos processos (-j 2 ou 3) por causa da memória. Sai 0 só se todos os lotes
passarem; lote que falha tem a saída impressa inteira.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def modulos(raiz: Path) -> list[str]:
    """Os módulos que o `unittest discover -s tests -t .` acharia (test*.py fora de __pycache__)."""
    achados = []
    for arquivo in sorted((raiz / "tests").rglob("test*.py")):
        if "__pycache__" in arquivo.parts:
            continue
        achados.append(".".join(arquivo.relative_to(raiz).with_suffix("").parts))
    return achados


def dividir(pesos: dict[str, float], n: int) -> list[list[str]]:
    """Mais pesado primeiro, sempre para o lote mais leve; nenhum lote vazio."""
    lotes: list[list[str]] = [[] for _ in range(max(1, n))]
    carga = [0.0] * len(lotes)
    for mod in sorted(pesos, key=lambda m: (-pesos[m], m)):
        i = carga.index(min(carga))
        lotes[i].append(mod)
        carga[i] += pesos[mod]
    return [lote for lote in lotes if lote]


def _num(padrao: str, texto: str) -> int:
    return sum(int(x) for x in re.findall(padrao, texto))


def somar(saidas: list[str]) -> tuple[int, int, int, int]:
    """(testes, pulados, falhas, erros) somados das saídas do unittest."""
    texto = "\n".join(saidas)
    return (
        _num(r"Ran (\d+) tests?", texto),
        _num(r"skipped=(\d+)", texto),
        _num(r"failures=(\d+)", texto),
        _num(r"errors=(\d+)", texto),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="suíte inteira em paralelo")
    parser.add_argument(
        "-j", type=int, default=os.cpu_count() or 2, help="processos (padrão: núcleos)"
    )
    args = parser.parse_args(argv)
    mods = modulos(RAIZ)
    pesos = {m: (RAIZ / Path(*m.split("."))).with_suffix(".py").stat().st_size for m in mods}
    lotes = dividir(pesos, args.j)
    env = {**os.environ, "PYTHONPATH": str(RAIZ / "src")}
    inicio = time.monotonic()
    procs = [
        subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "unittest", *lote],
            cwd=RAIZ,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        for lote in lotes
    ]
    saidas, ruins = [], 0
    for proc in procs:
        out, _ = proc.communicate()
        saidas.append(out)
        if proc.returncode != 0:
            ruins += 1
            print(out)
    testes, pulados, falhas, erros = somar(saidas)
    estado = "OK" if ruins == 0 else "FALHOU"
    print(
        f"{estado}: {testes} testes ({pulados} pulados, {falhas} falhas, {erros} erros) "
        f"em {len(lotes)} processos, {time.monotonic() - inicio:.0f} s"
    )
    return 0 if ruins == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
