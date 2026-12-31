"""A bateria sorteada (`scripts/prova.py`): repete, conta certo e percebe proteção estragada."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from scripts import prova

from tests.helpers import REPO
from tests.prova import AREAS

QUICK = ["config", "mensagens", "agendador", "enderecos", "segredos", "acoes"]


def small(name: str) -> float:
    return 60 / AREAS[name].total


class ProvaTest(unittest.TestCase):
    def test_areas_rapidas_passam_e_percebem_a_sabotagem(self) -> None:
        for name in QUICK:
            with self.subTest(name):
                good = prova.one_area(name, 5, small(name), None, False)
                self.assertIsNone(good["falha"], good)
                self.assertEqual((good["casos"], good["pedidos"]), (60, 60))
                bad = prova.one_area(name, 5, small(name) * 5, None, True)
                self.assertIsNotNone(bad["falha"], name)
                # O mesmo caso, sozinho, falha de novo; sem a sabotagem, passa.
                again = prova.one_area(name, 5, 1, bad["falha"]["caso"], True)
                self.assertIsNotNone(again["falha"], name)
                self.assertIsNone(prova.one_area(name, 5, 1, bad["falha"]["caso"], False)["falha"])

    def test_toda_area_diz_o_que_confere_e_como_e_estragada(self) -> None:
        for name, area in AREAS.items():
            self.assertTrue(area.about and area.total, name)
            self.assertIn("sabotage", vars(area), name)

    def run_main(self, reply: subprocess.CompletedProcess[str], *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with (
            mock.patch.object(prova.subprocess, "run", return_value=reply),
            mock.patch.object(sys, "argv", ["prova", "--area", "fila", *argv]),
            contextlib.redirect_stdout(out),
        ):
            return prova.main(), out.getvalue()

    def test_area_que_morre_ou_roda_pela_metade_conta_como_falha(self) -> None:
        half = {"area": "fila", "casos": 3, "pedidos": 9, "falha": None, "segundos": 1.0}
        for text in ("", prova.MARK + json.dumps(half)):
            code, out = self.run_main(subprocess.CompletedProcess([], 0, text, ""))
            self.assertEqual(code, 1)
            self.assertIn("FALHOU: 0 de 1", out)

    def test_sabotagem_que_ninguem_percebe_conta_como_falha(self) -> None:
        whole = {"area": "fila", "casos": 9, "pedidos": 9, "falha": None, "segundos": 1.0}
        dead = {**whole, "casos": 0, "falha": {"caso": None, "erro": "não abriu"}}
        for found in (whole, dead):
            reply = subprocess.CompletedProcess([], 0, prova.MARK + json.dumps(found), "")
            self.assertEqual(self.run_main(reply, "--sabotar")[0], 1)

    def test_roda_pela_linha_de_comando(self) -> None:
        found = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "prova.py"), "--area", "segredos", "--vezes",
             "0.01"],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )  # fmt: skip
        self.assertEqual(found.returncode, 0, found.stdout + found.stderr)
        self.assertIn("PASSOU: 1 de 1 áreas, 60 casos", found.stdout)


@unittest.skipIf(os.name == "nt", "as áreas lentas usam permissão, sinal e porta do Linux")
class SabotagemTest(unittest.TestCase):
    """A sabotagem troca uma função pelo nome: mudou de arquivo, e a prova fica cega sem avisar."""

    def test_as_outras_areas_tambem_percebem(self) -> None:
        for name in sorted(set(AREAS) - set(QUICK)):
            with self.subTest(name):
                bad = prova.one_area(name, 1, 1, None, True)["falha"]
                self.assertIsNotNone(bad, "a sabotagem não faz efeito")
                # Sem a sabotagem o mesmo caso passa: a falha veio dela, não da prova quebrada.
                self.assertIsNone(prova.one_area(name, 1, 1, bad["caso"], False)["falha"])


if __name__ == "__main__":
    unittest.main()
