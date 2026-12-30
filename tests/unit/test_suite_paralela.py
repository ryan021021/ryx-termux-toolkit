"""scripts/suite.py: a suíte dividida em processos; nenhum módulo some nem repete."""

from __future__ import annotations

import importlib.util
import sys
import unittest

from tests.helpers import REPO

_spec = importlib.util.spec_from_file_location("suite", REPO / "scripts" / "suite.py")
suite = importlib.util.module_from_spec(_spec)
sys.modules["suite"] = suite
_spec.loader.exec_module(suite)


class DividirTest(unittest.TestCase):
    def test_cada_modulo_em_exatamente_um_lote_e_pesados_espalhados(self):
        pesos = {"a": 10, "b": 9, "c": 1, "d": 1, "e": 1, "f": 1}
        lotes = suite.dividir(pesos, 2)
        juntos = [m for lote in lotes for m in lote]
        self.assertEqual(sorted(juntos), sorted(pesos))
        self.assertEqual(len(juntos), len(set(juntos)))
        self.assertFalse(any({"a", "b"} <= set(lote) for lote in lotes), lotes)

    def test_mais_lotes_que_modulos_nao_cria_lote_vazio(self):
        self.assertEqual(sorted(map(sorted, suite.dividir({"a": 1, "b": 1}, 4))), [["a"], ["b"]])

    def test_acha_todos_os_modulos_de_teste_do_repositorio(self):
        mods = suite.modulos(REPO)
        self.assertIn("tests.unit.test_suite_paralela", mods)
        self.assertIn("tests.integration.test_mesh_ssh", mods)
        self.assertFalse(
            [m for m in mods if "__pycache__" in m or not m.split(".")[-1].startswith("test")]
        )

    def test_soma_as_contagens_do_unittest(self):
        saidas = ["Ran 10 tests in 1.0s\n\nOK (skipped=2)\n", "Ran 5 tests in 0.5s\n\nOK\n"]
        self.assertEqual(suite.somar(saidas), (15, 2, 0, 0))
        ruim = ["Ran 3 tests in 1s\n\nFAILED (failures=1, errors=2, skipped=1)\n"]
        self.assertEqual(suite.somar(ruim), (3, 1, 1, 2))


if __name__ == "__main__":
    unittest.main()
