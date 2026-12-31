"""As fontes inteiras da loja (ADR-0032), com listas do apt escritas aqui."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ryx.shop import sources


def sheet(name, about="A tool", size="2048"):
    return f"Package: {name}\nInstalled-Size: {size}\nDescription: {about}\n continua: aqui\n"


class SourcesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.prefix = Path(tmp.name)
        (self.prefix / "etc/apt/sources.list.d").mkdir(parents=True)
        (self.prefix / "var/lib/apt/lists").mkdir(parents=True)

    def put(self, mark, *sheets):
        path = self.prefix / "var/lib/apt/lists" / f"x_{mark}_binary-aarch64_Packages"
        path.write_text("\n".join(sheets), encoding="utf-8")

    def test_fonte_desligada_nao_aparece_e_nome_repetido_vale_o_do_termux(self):
        self.put("termux-main", sheet("git", "Fast version control"), sheet("libgit", "x"))
        self.put("tur-packages", sheet("git", "Outro git"), sheet("jogo", "A puzzle game"))
        self.assertEqual([x.name for x in sources.packages(self.prefix)], ["git", "libgit"])
        (self.prefix / "etc/apt/sources.list.d/tur.list").write_text("deb x")
        found = {x.name: x for x in sources.packages(self.prefix)}
        self.assertEqual((found["git"].source, found["git"].mb), ("termux", 2))
        self.assertEqual(found["jogo"].topic, "Jogos e emuladores")
        rows = {x["id"]: x for x in sources.overview(self.prefix)}
        self.assertEqual((rows["comunidade"]["on"], rows["comunidade"]["count"]), (True, 1))
        self.assertEqual((rows["root"]["on"], rows["root"]["count"]), (False, None))

    def test_ficha_estranha_nao_entra_nem_derruba(self):
        self.put(
            "termux-main",
            sheet("--mau"), sheet("a b"), sheet("../x"), "Package\n: \n", "lixo\x00\n",
            sheet("bom", "limpo\x1b[2J", "²"), sheet("grande", size="9" * 5000),
        )  # fmt: skip
        found = sources.packages(self.prefix)
        self.assertEqual([(x.name, x.mb) for x in found], [("bom", None), ("grande", None)])
        self.assertNotIn("\x1b", found[0].about)

    def test_paginas_e_assuntos(self):
        many = [sheet(f"jogo{n:03}", "A game") for n in range(sources.PAGE + 5)]
        self.put("termux-main", *many, sheet("libjogo", "Game library"), sheet("jogo", "Chess"))
        items = sources.packages(self.prefix)
        first, last = sources.browse(items), sources.browse(items, page=1)
        self.assertEqual((first["total"], first["more"], last["more"]), (46, True, False))
        self.assertEqual(len(first["items"]) + len(last["items"]), first["total"])
        self.assertNotIn("libjogo", [x.name for x in first["items"] + last["items"]])
        self.assertEqual(sources.browse(items, "jogo")["items"][0].name, "jogo")
        pieces = sources.browse(items, subject=sources.PIECES)
        self.assertEqual([x.name for x in pieces["items"]], ["libjogo"])
        self.assertEqual(sources.browse(items, page=999)["items"], [])
        self.assertEqual(sources.browse(items, "nada disso")["total"], 0)

    def test_cada_fonte_vem_de_um_pacote_do_termux(self):
        for item in sources.SOURCES[1:]:
            self.assertRegex(item.package, r"\A[a-z0-9]+-repo\Z")
            self.assertTrue(item.file.endswith(".list"))
        self.assertTrue(sources.CATALOGUE["comunidade"].pin)


if __name__ == "__main__":
    unittest.main()
