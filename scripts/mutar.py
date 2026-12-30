#!/usr/bin/env python3
"""Mutação por tabela: troca um trecho da fonte, roda os testes e conta quem morreu.

Uso: python scripts/mutar.py tests/mutantes/<fatia>.json [--raiz .]

O JSON tem {"fonte": "src/...py", "testes": ["tests.unit.test_x", ...],
"mutantes": [[nome, antigo, novo], ...]}. Cada `antigo` precisa aparecer UMA vez na fonte; senão o
mutante é "não aplicado" (tabela velha, conserte-a). A fonte volta byte a byte no fim, mesmo com
erro ou Ctrl+C. Sai 0 só com todos mortos e todos aplicados.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

TIMEOUT_S = 300


@dataclass
class Relatorio:
    mortos: list[str] = field(default_factory=list)
    vivos: list[str] = field(default_factory=list)
    nao_aplicados: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.vivos and not self.nao_aplicados

    def resumo(self) -> str:
        total = len(self.mortos) + len(self.vivos) + len(self.nao_aplicados)
        linhas = [f"{len(self.mortos)}/{total} mortos"]
        linhas += [f"  VIVO: {nome}" for nome in self.vivos]
        linhas += [f"  NÃO APLICADO: {nome}" for nome in self.nao_aplicados]
        return "\n".join(linhas)


def _rodar_testes(testes: list[str], raiz: Path) -> bool:
    """True se os testes passaram (mutante vivo).

    Cada rodada tem o seu cache. O Python só compara data (em segundos) e tamanho do `.pyc`: dois
    mutantes do mesmo tamanho no mesmo segundo rodariam o código do anterior.
    """
    with tempfile.TemporaryDirectory() as cache:
        env = {**os.environ, "PYTHONPATH": str(raiz / "src"), "PYTHONPYCACHEPREFIX": cache}
        feito = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "unittest", *testes],
            cwd=raiz,
            env=env,
            capture_output=True,
            timeout=TIMEOUT_S,
            check=False,
        )
    return feito.returncode == 0


def run(
    config: dict, raiz: Path, runner: Callable[[list[str], Path], bool] = _rodar_testes
) -> Relatorio:
    fonte = raiz / config["fonte"]
    original = fonte.read_bytes()
    texto = original.decode("utf-8")
    relatorio = Relatorio()
    try:
        for nome, antigo, novo in config["mutantes"]:
            if texto.count(antigo) != 1:
                relatorio.nao_aplicados.append(nome)
                continue
            fonte.write_bytes(texto.replace(antigo, novo).encode("utf-8"))
            (relatorio.vivos if runner(config["testes"], raiz) else relatorio.mortos).append(nome)
    finally:
        fonte.write_bytes(original)
    return relatorio


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="mutação por tabela")
    parser.add_argument("tabela", help="JSON com fonte, testes e mutantes")
    parser.add_argument("--raiz", default=".", help="raiz do repositório (padrão: pasta atual)")
    args = parser.parse_args(argv)
    config = json.loads(Path(args.tabela).read_text(encoding="utf-8"))
    relatorio = run(config, Path(args.raiz).resolve())
    print(relatorio.resumo())
    return 0 if relatorio.ok else 1


if __name__ == "__main__":
    sys.exit(main())
