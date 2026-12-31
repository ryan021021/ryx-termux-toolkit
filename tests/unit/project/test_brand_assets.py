"""Marca: assets/, tokens.json contra o painel, e scripts/validate-assets.py."""

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from tests.helpers import REPO

ASSETS = REPO / "assets"
SCRIPT = REPO / "scripts" / "validate-assets.py"
spec = importlib.util.spec_from_file_location("validate_assets", SCRIPT)
validator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validator)

TOKENS = json.loads((ASSETS / "tokens.json").read_text(encoding="utf-8"))
CSS = re.sub(
    r"/\*.*?\*/",
    "",
    (REPO / "src" / "ryx" / "static" / "panel.css").read_text(encoding="utf-8"),
    flags=re.S,
)
VALUE = re.compile(
    r"var\(--([\w-]+)\)$|color-mix\(in srgb, var\(--([\w-]+)\) (\d+)%, var\(--([\w-]+)\)\)$"
)
GRAPHIC_BACKGROUNDS = ["line", "limb"]  # barra, fio e ponto do histórico: nunca levam texto


def css_value(text):
    """`var(--x)` vira "x"; `color-mix(...)` vira ["x", 46, "y"]; o resto não é cor nossa."""
    match = VALUE.match(text.strip())
    if not match:
        return None
    return match[1] or [match[2], int(match[3]), match[4]]


def root_of(name):
    return ET.fromstring((ASSETS / name).read_text(encoding="utf-8"))  # noqa: S314 - arquivo nosso


def rgb(ref):
    if isinstance(ref, list):
        one, share, two = rgb(ref[0]), ref[1] / 100, rgb(ref[2])
        return [a * share + b * (1 - share) for a, b in zip(one, two, strict=True)]
    if ref in TOKENS["usos"]:
        return rgb(TOKENS["usos"][ref])
    return [int(TOKENS["paleta"][ref][i : i + 2], 16) / 255 for i in (1, 3, 5)]


def contrast(one, two):
    def luminance(ref):
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb(ref)]
        return sum(a * b for a, b in zip((0.2126, 0.7152, 0.0722), linear, strict=True))

    low, high = sorted((luminance(one), luminance(two)))
    return (high + 0.05) / (low + 0.05)


def css_rules():
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS):
        if ":root" not in selector:
            pairs = (item.split(":", 1) for item in body.split(";") if ":" in item)
            yield selector.strip(), {key.strip(): value for key, value in pairs}


class TokensTest(unittest.TestCase):
    def test_painel_e_tokens_dizem_o_mesmo(self):
        root = re.search(r":root\s*\{([^}]*)\}", CSS)[1]
        declared = dict(re.findall(r"--([\w-]+):\s*([^;]+);", root))
        palette = {k: v.lower() for k, v in declared.items() if v.startswith("#")}
        uses = {k: css_value(v) for k, v in declared.items() if css_value(v)}
        self.assertEqual(palette, TOKENS["paleta"])
        self.assertEqual(uses, TOKENS["usos"])

    def test_paleta_e_a_aprovada(self):
        charter = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
        approved = re.findall(r"^\| (\w+) \| `(#[0-9A-F]{6})` \|", charter, re.M)
        self.assertEqual({k.lower(): v.lower() for k, v in approved}, TOKENS["paleta"])

    def test_contraste_dos_pares(self):
        self.assertAlmostEqual(contrast("ice", "ice"), 1)
        for group in TOKENS["contraste"]:
            for front in group["frente"]:
                for back in group["fundos"]:
                    with self.subTest(frente=front, fundo=back):
                        self.assertGreaterEqual(contrast(front, back), group["minimo"])

    def test_todo_texto_e_fundo_do_painel_esta_na_lista_de_contraste(self):
        text_pairs = [
            (front, back)
            for group in TOKENS["contraste"]
            if group["minimo"] >= 4.5
            for front in group["frente"]
            for back in group["fundos"]
        ]
        fronts, backs, seen = [p[0] for p in text_pairs], [p[1] for p in text_pairs], 0
        for selector, rule in css_rules():
            is_text = re.search(r"\.map (text|\.note)", selector)
            front = css_value(rule.get("color", rule.get("fill", "") if is_text else ""))
            back = css_value(rule.get("background", ""))
            with self.subTest(regra=selector):
                if front:
                    seen += 1
                    self.assertIn(front, fronts)
                if back and back not in GRAPHIC_BACKGROUNDS:
                    seen += 1
                    self.assertIn(back, backs)
                if front and back:
                    self.assertIn((front, back), text_pairs)
        self.assertGreater(seen, 30, "o teste deixou de enxergar as regras do painel")


class RealAssetsTest(unittest.TestCase):
    def test_assets_do_repositorio_passam(self):
        self.assertEqual(validator.validate(ASSETS)[1], [])

    def test_nome_e_slogan_exatos(self):
        self.assertEqual(TOKENS["nome"], "KRAKEN MESH")
        self.assertEqual(TOKENS["slogan"], "MANY DEVICES. ONE SWARM. YOUR RULES.")
        banner = root_of("banner.svg")
        logo = root_of("logo.svg")
        self.assertEqual(banner.get("aria-label"), f"{TOKENS['nome']}. {TOKENS['slogan']}")
        self.assertEqual(logo.get("aria-label"), TOKENS["nome"])

    def test_marca_e_contorno_e_nao_depende_de_fonte(self):
        for name in ("banner.svg", "logo.svg"):
            self.assertNotIn("<text", (ASSETS / name).read_text(encoding="utf-8"))

    def test_terminal_mostra_a_saida_real_do_comando(self):
        root = root_of("terminal-preview.svg")
        shown = ["".join(node.itertext()) for node in root.iter(validator.SVG + "text")]
        self.assertEqual(shown[0], "$ ryx ai status")
        with tempfile.TemporaryDirectory() as home:
            env = {k: v for k, v in os.environ.items() if not k.startswith("RYX_")}
            env |= {"HOME": home, "RYX_HOME": str(Path(home) / "ryx"), "PYTHONUTF8": "1"}
            done = subprocess.run(
                [sys.executable, "-m", "ryx", "ai", "status"],
                env=env | {"PYTHONPATH": str(REPO / "src")},
                capture_output=True,
                encoding="utf-8",
                timeout=60,
                check=True,
            )
        self.assertEqual(shown[1:], done.stdout.splitlines())


class ValidatorTest(unittest.TestCase):
    """Cada defeito prometido, plantado numa cópia que antes passava."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "assets"
        shutil.copytree(ASSETS, self.dir)
        self.assertEqual(self.problems(), [])

    def problems(self):
        return validator.validate(self.dir)[1]

    def run_main(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = validator.main(["--assets", str(self.dir)])
        return code, out.getvalue(), err.getvalue()

    def edit_manifest(self, change):
        path = self.dir / "manifest.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")

    def assert_only(self, *expected):
        """Exatamente estes problemas, na ordem: um defeito não pode passar pelo motivo errado."""
        found = self.problems()
        self.assertEqual(len(found), len(expected), found)
        for problem, needle in zip(found, expected, strict=True):
            self.assertIn(needle, problem)

    def test_defeitos_dentro_do_svg(self):
        good = (self.dir / "logo.svg").read_text(encoding="utf-8")
        inside = {
            "script no SVG": ["<script>1</script>"],
            "script no atributo": [
                '<g onload="x()"/>',
                '<use href="javascript:x()"/>',
            ],
            "referência externa": [
                '<use href="https://example.invalid/a.svg#b"/>',
                '<use xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="//example.invalid"/>',
                '<g clip-path="url(outro.svg#a)"/>',
            ],
            "id que não existe": ['<use href="#nada"/>'],
            "imagem ou dado embutido": ['<use href="data:image/png;base64,iVBORw0KGgo="/>'],
            "cor fora da paleta": [
                '<g fill="#22c55e"/>',
                '<g fill="red"/>',
                '<g stroke="rgb(1,2,3)"/>',
                '<g fill="currentColor"/>',
                '<rect width="1" height="1"/>',
                '<g fill="#123"/>',
            ],
            "atributo style": ['<g style="fill:red"/>'],
            "elemento não aceito": [
                "<style>@import 'x.css'</style>",
                "<foreignObject/>",
                '<animate attributeName="fill"/>',
                '<path xmlns="urn:x" fill="none"/>',
            ],
        }
        for needle, snippets in inside.items():
            for snippet in snippets:
                with self.subTest(trecho=snippet):
                    bad = good.replace("</svg>", snippet + "</svg>")
                    (self.dir / "logo.svg").write_text(bad, encoding="utf-8")
                    self.assert_only(needle)
        png = '<image href="data:image/png;base64,iVBORw0KGgo="/></svg>'
        (self.dir / "logo.svg").write_text(good.replace("</svg>", png), encoding="utf-8")
        self.assert_only("SVG de marca é só vetor", "imagem ou dado embutido")

    def test_svg_invalido(self):
        good = (self.dir / "logo.svg").read_text(encoding="utf-8")
        cases = {
            "SVG inválido": [
                good.replace("</svg>", ""),
                "",
                good.replace(' xmlns="http://www.w3.org/2000/svg"', ""),
                '<!DOCTYPE svg [<!ENTITY a "b">]>' + good,
                '<?xml-stylesheet href="https://example.invalid/a.css"?>' + good,
            ],
            "sem viewBox": [
                good.replace(' viewBox="0 0 128 128"', ""),
                good.replace("0 0 128 128", "0 0 128"),
                good.replace("0 0 128 128", "0 0 0 128"),
                good.replace("0 0 128 128", "0 0 nan 128"),
            ],
            "medida diferente": [good.replace(' width="128" height', ' width="64" height')],
        }
        for needle, texts in cases.items():
            for text in texts:
                with self.subTest(inicio=text[:90], esperado=needle):
                    self.assertNotEqual(text, good)
                    (self.dir / "logo.svg").write_text(text, encoding="utf-8")
                    self.assert_only(needle)
        (self.dir / "logo.svg").write_bytes(b"\x89PNG\r\n\x1a\n")
        self.assert_only("SVG inválido")

    def test_cor_curta_e_maiuscula_da_paleta_passam(self):
        path = self.dir / "logo.svg"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("#9cff45", "#9CFF45"), encoding="utf-8")
        self.assertEqual(self.problems(), [])
        self.assertEqual(validator.full_hex("#0Fa"), "#00ffaa")
        self.assertEqual(validator.full_hex("none"), "none")

    def test_arquivo_ausente(self):
        (self.dir / "logo.svg").unlink()
        self.assert_only("logo.svg: arquivo ausente")

    def test_arquivo_fora_do_manifesto(self):
        (self.dir / "sub").mkdir()
        (self.dir / "sub" / "novo.png").write_bytes(b"x")
        self.assert_only("sub/novo.png: arquivo fora do manifesto")

    def test_id_repetido_inclusive_com_bloqueado(self):
        self.edit_manifest(lambda d: d["assets"][1].update(id="banner"))
        self.assert_only("banner: id repetido")
        self.edit_manifest(lambda d: d["assets"][1].update(id="icones"))
        self.assert_only("icones: id repetido")

    def test_caminho_repetido(self):
        self.edit_manifest(lambda d: d["assets"].append(d["assets"][0] | {"id": "outro"}))
        self.assert_only("banner.svg: caminho repetido")

    def test_campo_faltando_estado_e_medida(self):
        self.edit_manifest(lambda d: d["assets"][0].pop("licenca"))
        self.assert_only("campo faltando no manifesto: licenca")
        self.edit_manifest(
            lambda d: d["assets"][0].update(licenca="MIT", validacao={"estado": "ok", "como": "x"})
        )
        self.assert_only("validacao precisa")
        self.edit_manifest(
            lambda d: d["assets"][0].update(
                validacao={"estado": "PASS", "como": "x"}, dimensoes={"largura": 1, "altura": 160}
            )
        )
        self.assert_only("medida diferente")

    def test_caminho_fora_da_pasta_e_formato(self):
        shutil.copy(self.dir / "logo.svg", self.dir.parent / "logo.svg")
        for where in ("../logo.svg", str(self.dir.parent / "logo.svg")):
            self.edit_manifest(lambda d, where=where: d["assets"][1].update(caminho=where))
            self.assert_only("caminho precisa ser relativo", "logo.svg: arquivo fora do manifesto")
        self.edit_manifest(lambda d: d["assets"][1].update(caminho="logo.svg", formato="png"))
        self.assert_only("formato sem conferência")

    @unittest.skipIf(os.name == "nt", "link simbólico pede permissão no Windows")
    def test_medida_do_jpeg_vem_da_propria_imagem(self):
        found = validator.jpeg_size((REPO / "assets" / "kraken.jpg").read_bytes())
        self.assertEqual(found, [2000, 1125])
        for bad in (b"", b"\xff\xd8\xff", b"\xff\xd8\xff\xe0\x00\x00", b"\x89PNG" * 9):
            self.assertIsNone(validator.jpeg_size(bad))

    def test_link_para_fora_da_pasta(self):
        (self.dir / "logo.svg").rename(self.dir.parent / "fora.svg")
        (self.dir / "logo.svg").symlink_to(self.dir.parent / "fora.svg")
        self.assert_only("caminho leva para fora da pasta")

    def test_codigos_de_saida(self):
        self.assertEqual(self.run_main()[0], 0)
        (self.dir / "sobra.txt").write_text("x", encoding="utf-8")
        first = self.run_main()
        self.assertEqual(first[0], 1)
        self.assertIn("sobra.txt", first[1])
        self.assertEqual(first, self.run_main())
        for name, text in (("tokens.json", "{}"), ("manifest.json", "[]"), ("manifest.json", "{")):
            with self.subTest(arquivo=name, texto=text):
                (self.dir / name).write_text(text, encoding="utf-8")
                code, _, err = self.run_main()
                self.assertEqual(code, 2)
                self.assertIn(name, err)
        with (
            self.assertRaises(SystemExit) as stop,
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            validator.main(["--help"])
        self.assertEqual(stop.exception.code, 0)
        self.assertIn("Saída 0", out.getvalue())


if __name__ == "__main__":
    unittest.main()
