"""scripts/suite.py: a suíte dividida em processos; nenhum módulo some nem repete."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import REPO

FORA = """
import unittest
class Fora(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raise unittest.SkipTest("sem o programa")
    def test_a(self): pass
    def test_b(self): pass
class Dentro(unittest.TestCase):
    def test_c(self): self.fail("de propósito")
"""

_spec = importlib.util.spec_from_file_location("suite", REPO / "scripts" / "suite.py")
suite = importlib.util.module_from_spec(_spec)
sys.modules["suite"] = suite
_spec.loader.exec_module(suite)


class DividirTest(unittest.TestCase):
    def test_grande_vai_por_classe_e_nenhum_teste_some(self):
        contagem = {"g": {"A": 9, "B": 1}, "p": {"C": 2, "D": 1}, "q": {"E": 4, "": 1}}
        pesos = {"g": suite.GRANDE, "p": 10, "q": suite.GRANDE * 3}
        achadas = suite.partes(contagem, pesos)
        self.assertEqual(achadas, [("q", 5), ("g.A", 9), ("g.B", 1), ("p", 3)])

    def test_acha_todos_os_modulos_de_teste_do_repositorio(self):
        mods = suite.modulos(REPO)
        self.assertIn("tests.unit.project.test_suite_paralela", mods)
        self.assertIn("tests.integration.test_mesh_ssh", mods)
        self.assertFalse(
            [m for m in mods if "__pycache__" in m or not m.split(".")[-1].startswith("test")]
        )

    def test_soma_as_contagens_do_unittest(self):
        saidas = ["Ran 10 tests in 1.0s\n\nOK (skipped=2)\n", "Ran 5 tests in 0.5s\n\nOK\n"]
        self.assertEqual(suite.somar(saidas), (15, 2, 0, 0))
        ruim = ["Ran 3 tests in 1s\n\nFAILED (failures=1, errors=2, skipped=1)\n"]
        self.assertEqual(suite.somar(ruim), (3, 1, 1, 2))

    def test_classe_pulada_inteira_entra_na_conta_e_so_ela(self):
        contagem = {"tests.x": {"A": 4, "B": 2}}
        saida = "PULOU A CLASSE tests.x.A\n\nRan 2 tests in 0.1s\n\nOK (skipped=1)\n"
        self.assertEqual(suite.puladas(saida, contagem), 4)
        self.assertEqual(suite.puladas("PULOU A CLASSE tests.outro.A", contagem), 0)
        self.assertEqual(suite.puladas("Ran 0 tests in 0.0s\n\nOK\n", contagem), 0)

    def test_o_processo_de_verdade_avisa_a_classe_pulada(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "test_fora.py").write_text(FORA, encoding="utf-8")
            feito = subprocess.run(  # noqa: S603
                [sys.executable, "-c", suite.RODAR, "test_fora"], cwd=tmp, capture_output=True,
                text=True, check=False, timeout=60,
            )  # fmt: skip
        saida = feito.stdout + feito.stderr
        self.assertEqual(suite.somar([saida])[0], 1, saida)
        self.assertEqual(suite.puladas(saida, {"test_fora": {"Fora": 2, "Dentro": 1}}), 2)
        self.assertEqual(feito.returncode, 1)  # a falha de `Dentro` continua aparecendo


if __name__ == "__main__":
    unittest.main()
