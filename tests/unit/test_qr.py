"""O QR conferido com valores publicados da norma, sem depender de leitor instalado."""

from __future__ import annotations

import unittest

from ryx.network import qr


class QrTest(unittest.TestCase):
    def test_bytes_do_exemplo_publicado(self):
        version, words = qr._codewords("HELLO WORLD")  # exemplo 1-M dos manuais da ISO 18004
        self.assertEqual(version, 1)
        data = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17]
        self.assertEqual(words, [*data, 196, 35, 39, 119, 235, 215, 231, 226, 93, 23])

    def test_formato_da_tabela_da_norma(self):
        table = ("101010000010010", "101000100100101", "101111001111100", "101101101001011",
                 "100010111111001", "100000011001110", "100111110010111",
                 "100101010100000")  # fmt: skip
        self.assertEqual(tuple(f"{qr._format(mask):015b}" for mask in range(8)), table)

    def test_desenhos_fixos(self):
        for text, size in (("A", 21), ("A" * 31, 25), ("A" * 61, 29)):
            grid = qr.make(text)
            self.assertEqual((len(grid), {len(line) for line in grid}), (size, {size}))
            for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
                self.assertTrue(all(grid[top][left : left + 7]))
                self.assertFalse(any(grid[top + 1][left + 1 : left + 6]))
                self.assertTrue(
                    all(all(line[left + 2 : left + 5]) for line in grid[top + 2 : top + 5])
                )
            self.assertEqual(grid[6][8 : size - 8], [c % 2 == 0 for c in range(8, size - 8)])
            self.assertTrue(grid[size - 8][8])

    def test_o_que_nao_cabe_e_recusado(self):
        for text in ("", "minúscula", "A" * 62, "a", "\n"):
            with self.subTest(text), self.assertRaises(ValueError):
                qr.make(text)


if __name__ == "__main__":
    unittest.main()
