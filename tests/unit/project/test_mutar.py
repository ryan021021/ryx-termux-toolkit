"""scripts/mutar.py: mutação por tabela. Devolve mortos, vivos e não aplicados."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import REPO

_spec = importlib.util.spec_from_file_location("mutar", REPO / "scripts" / "mutar.py")
mutar = importlib.util.module_from_spec(_spec)
sys.modules["mutar"] = mutar  # o @dataclass procura o módulo aqui
_spec.loader.exec_module(mutar)

FONTE = b"def dobro(x):\r\n    return x * 2\r\n\r\n\r\ndef sempre():\r\n    return 1\r\n"
TESTE = (
    b"import unittest\nfrom alvo import dobro\n\n\n"
    b"class T(unittest.TestCase):\n    def test_dobro(self):\n"
    b"        self.assertEqual(dobro(3), 6)\n"
)


class MutarTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "alvo.py").write_bytes(FONTE)
        (self.root / "test_alvo.py").write_bytes(TESTE)

    def tearDown(self):
        self._tmp.cleanup()

    def config(self, mutantes):
        return {"fonte": "src/alvo.py", "testes": ["test_alvo"], "mutantes": mutantes}

    def test_separa_mortos_vivos_e_nao_aplicados_e_restaura_os_bytes(self):
        rel = mutar.run(
            self.config(
                [
                    ["dobro vira triplo", "return x * 2", "return x * 3"],
                    ["sempre sem teste", "return 1", "return 2"],
                    ["texto que não existe", "return y", "return z"],
                ]
            ),
            self.root,
        )
        self.assertEqual(rel.mortos, ["dobro vira triplo"])
        self.assertEqual(rel.vivos, ["sempre sem teste"])
        self.assertEqual(rel.nao_aplicados, ["texto que não existe"])
        self.assertEqual((self.root / "src" / "alvo.py").read_bytes(), FONTE)  # CRLF intacto
        self.assertFalse(rel.ok)

    def test_mutantes_do_mesmo_tamanho_no_mesmo_segundo_nao_se_confundem(self):
        fonte = self.root / "src" / "alvo.py"

        def mesmo_segundo(testes, raiz):
            os.utime(fonte, (1_700_000_000, 1_700_000_000))
            return mutar._rodar_testes(testes, raiz)

        mutantes = [["morre", "x * 2", "x * 3"], ["vive", "return 1", "return 2"]]
        with mock.patch.dict(os.environ):
            os.environ.pop("PYTHONDONTWRITEBYTECODE", None)  # sem cache não há o que confundir
            rel = mutar.run(self.config(mutantes), self.root, runner=mesmo_segundo)
        self.assertEqual((rel.mortos, rel.vivos), (["morre"], ["vive"]))

    def test_texto_repetido_nao_e_aplicado(self):
        rel = mutar.run(self.config([["ambíguo", "return", "pass"]]), self.root)
        self.assertEqual(rel.nao_aplicados, ["ambíguo"])

    def test_tudo_morto_e_ok(self):
        rel = mutar.run(self.config([["dobro vira triplo", "x * 2", "x * 3"]]), self.root)
        self.assertTrue(rel.ok)

    def test_restaura_mesmo_quando_o_teste_explode(self):
        def explode(*_a, **_k):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            mutar.run(
                self.config([["dobro vira triplo", "x * 2", "x * 3"]]), self.root, runner=explode
            )
        self.assertEqual((self.root / "src" / "alvo.py").read_bytes(), FONTE)

    def test_cli_le_o_json_e_sai_1_com_vivo(self):
        tabela = self.root / "m.json"
        tabela.write_text(
            json.dumps(self.config([["sempre sem teste", "return 1", "return 2"]])),
            encoding="utf-8",
        )
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida):
            self.assertEqual(mutar.main([str(tabela), "--raiz", str(self.root)]), 1)
        self.assertIn("VIVO: sempre sem teste", saida.getvalue())
        tabela.write_text(
            json.dumps(self.config([["dobro vira triplo", "x * 2", "x * 3"]])), encoding="utf-8"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mutar.main([str(tabela), "--raiz", str(self.root)]), 0)


if __name__ == "__main__":
    unittest.main()
