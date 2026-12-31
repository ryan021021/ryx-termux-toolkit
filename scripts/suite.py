#!/usr/bin/env python3
"""Suíte inteira em paralelo: uma fila de partes, com N processos pegando a próxima.

Uso: python scripts/suite.py [-j N] [--slow N]   (padrão: um processo por núcleo)

Arquivo pequeno roda inteiro num processo; arquivo grande é dividido por classe. Antes de rodar, a
suíte é contada: se o total que rodou não for o total contado, o resultado é FALHOU, mesmo sem erro.
Em celular, use poucos processos (-j 2 ou 3) por causa da memória. Parte que falha tem a saída
impressa inteira. `--slow` mostra as partes que mais demoraram.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
GRANDE = 16 * 1024  # bytes; daqui para cima vale abrir um processo por classe
CONTAR = """
import json, sys, unittest
def folhas(s):
    for t in s:
        yield from folhas(t) if isinstance(t, unittest.TestSuite) else (t,)
achados = {}
for nome in sys.argv[1:]:
    classes = achados.setdefault(nome, {})
    for t in folhas(unittest.defaultTestLoader.loadTestsFromName(nome)):
        c = type(t)
        chave = c.__name__ if getattr(sys.modules[nome], c.__name__, None) is c else ""
        classes[chave] = classes.get(chave, 0) + 1
print("\\n" + json.dumps(achados))
"""
# Classe pulada no setUpClass não entra no "Ran N": sai aqui pelo nome, para a conta fechar.
RODAR = """
import sys, unittest
feito = unittest.main(module=None, argv=["unittest", sys.argv[1]], exit=False).result
for teste, _ in feito.skipped:
    if teste.id().startswith("setUpClass ("):
        print("PULOU A CLASSE " + teste.id()[12:-1])
sys.exit(not feito.wasSuccessful())
"""
LIMITE_S = 1200  # uma parte sozinha; passou disso, travou


def modulos(raiz: Path) -> list[str]:
    """Os módulos que o `unittest discover -s tests -t .` acharia (test*.py fora de __pycache__)."""
    achados = []
    for arquivo in sorted((raiz / "tests").rglob("test*.py")):
        if "__pycache__" in arquivo.parts:
            continue
        achados.append(".".join(arquivo.relative_to(raiz).with_suffix("").parts))
    return achados


def partes(contagem: dict[str, dict[str, int]], pesos: dict[str, float]) -> list[tuple[str, int]]:
    """(nome para o unittest, quantos testes), da mais pesada para a mais leve."""
    achadas = []
    for mod, classes in contagem.items():
        total = sum(classes.values())
        # "" é teste que não dá para pedir pela classe, como o de um arquivo que não importa.
        if pesos[mod] < GRANDE or len(classes) < 2 or "" in classes:
            achadas.append((pesos[mod], mod, total))
            continue
        for classe, quantos in classes.items():
            achadas.append((pesos[mod] * quantos / total, f"{mod}.{classe}", quantos))
    achadas.sort(key=lambda item: (-item[0], item[1]))
    return [(nome, quantos) for _, nome, quantos in achadas]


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


def puladas(saida: str, contagem: dict[str, dict[str, int]]) -> int:
    """Quantos testes estavam nas classes que se pularam inteiras antes de começar."""
    total = 0
    for nome in re.findall(r"^PULOU A CLASSE (\S+)$", saida, re.M):
        mod, _, classe = nome.rpartition(".")
        total += contagem.get(mod, {}).get(classe, 0)
    return total


def _rodar(args: list[str], env: dict[str, str]) -> tuple[int, str, float]:
    inicio = time.monotonic()
    try:
        feito = subprocess.run(  # noqa: S603
            [sys.executable, *args], cwd=RAIZ, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False, timeout=LIMITE_S,
        )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        texto = (exc.stdout or b"").decode("utf-8", "replace")
        return 124, f"{texto}\npassou de {LIMITE_S} s", time.monotonic() - inicio
    texto = feito.stdout.decode("utf-8", "replace")
    return feito.returncode, texto, time.monotonic() - inicio


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="suíte inteira em paralelo")
    parser.add_argument(
        "-j", type=int, default=os.cpu_count() or 2, help="processos (padrão: núcleos)"
    )
    parser.add_argument("--slow", type=int, default=0, help="mostra as N partes mais demoradas")
    args = parser.parse_args(argv)
    env = {**os.environ, "PYTHONPATH": str(RAIZ / "src")}
    inicio = time.monotonic()
    mods = modulos(RAIZ)
    codigo, texto, _ = _rodar(["-c", CONTAR, *mods], env)
    if codigo != 0:
        print(f"{texto}\nFALHOU: não consegui contar os testes")
        return 1
    contagem = json.loads(texto.rstrip().rpartition("\n")[2])
    pesos = {m: (RAIZ / Path(*m.split("."))).with_suffix(".py").stat().st_size for m in mods}
    fila = partes(contagem, pesos)
    with ThreadPoolExecutor(max(1, args.j)) as grupo:
        feitas = list(grupo.map(lambda parte: _rodar(["-c", RODAR, parte[0]], env), fila))
    ruins = fora = 0
    for (nome, quantos), (codigo, saida, _) in zip(fila, feitas, strict=True):
        sem_rodar = puladas(saida, contagem)
        fora += sem_rodar
        rodou = somar([saida])[0] + sem_rodar
        if codigo != 0 or rodou != quantos:
            ruins += 1
            print(f"### {nome}: saída {codigo}, rodou {rodou} de {quantos}\n{saida}")
    for (nome, _), (_, _, durou) in sorted(
        zip(fila, feitas, strict=True), key=lambda item: -item[1][2]
    )[: args.slow]:
        print(f"{durou:6.1f} s  {nome}")
    testes, pulados, falhas, erros = somar([saida for _, saida, _ in feitas])
    testes += fora
    esperado = sum(quantos for _, quantos in fila)
    estado = "OK" if ruins == 0 and testes == esperado else "FALHOU"
    print(
        f"{estado}: {testes} testes de {esperado} ({pulados} pulados, {falhas} falhas, "
        f"{erros} erros, {fora} em classes puladas inteiras) em {len(fila)} partes, "
        f"{args.j} por vez, {time.monotonic() - inicio:.0f} s"
    )
    return 0 if estado == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
