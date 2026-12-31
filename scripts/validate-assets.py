#!/usr/bin/env python3
"""Confere os arquivos de marca em assets/ contra o manifesto e a paleta aprovada.

Uso: python scripts/validate-assets.py [--assets PASTA]
Lê manifest.json e tokens.json da pasta e procura: arquivo ausente ou fora do manifesto, id ou
caminho repetido, campo faltando, medida diferente, SVG inválido, sem viewBox, com script,
referência externa ou imagem embutida, e cor fora da paleta. De JPEG, só a medida.
Só lê; não usa a rede. Não julga beleza nem leitura: isso se confere olhando a imagem.
Saída 0 tudo certo; 1 achou problema; 2 uso errado, ou manifesto ou tokens ilegível.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parent.parent
MANIFEST, TOKENS = "manifest.json", "tokens.json"
FIELDS = (
    *("id", "nome", "caminho", "formato", "variante", "versao", "dimensoes"),
    *("largura_minima", "fundo", "origem", "licenca", "validacao"),
)
STATES = {"PASS", "FAIL", "WARN", "BLOCKED", "NOT RUN", "NOT VERIFIED"}

SVG = "{http://www.w3.org/2000/svg}"
SHAPES = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan"}
HIDDEN = {"defs", "clipPath", "mask"}  # o que está aqui dentro não aparece sozinho
# Lista do que pode, não do que é proibido: sem <style>, animação ou foreignObject para esconder cor
# ou endereço.
ELEMENTS = {
    *("svg", "g", "title", "desc", "use", "linearGradient", "radialGradient", "stop"),
    *SHAPES,
    *HIDDEN,
}
COLORS = {"fill", "stroke", "color", "stop-color"}
URL = re.compile(r"url\(\s*['\"]?([^)'\"]*)", re.I)


class SetupError(Exception):
    """Não dá para conferir: manifesto ou tokens ausente ou ilegível."""


def load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SetupError(f"não consegui ler {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise SetupError(f"{path.name} não é um objeto JSON")
    return data


def full_hex(color: str) -> str:
    color = color.strip().lower()
    short = re.fullmatch(r"#[0-9a-f]{3}", color)
    return "#" + "".join(c * 2 for c in color[1:]) if short else color


def check_attributes(node: ET.Element, tag: str, ids: set, palette: set[str]) -> Iterator[str]:
    for key, value in node.attrib.items():
        name = key.rpartition("}")[2]
        if name.lower().startswith("on"):
            yield f"script no atributo {name}"
        elif name in ("style", "class"):
            yield f"atributo {name} não é aceito; use fill, stroke e parecidos"
        targets = URL.findall(value) + ([value.strip()] if name in ("href", "src") else [])
        for target in targets:
            if target.lower().startswith("data:"):
                yield f"imagem ou dado embutido em <{tag}>"
            elif target.lower().startswith("javascript:"):
                yield f"script no atributo {name}"
            elif not target.startswith("#"):
                yield f"referência externa: {target[:80]}"
            elif target[1:] not in ids:
                yield f"referência a um id que não existe: {target[:80]}"
        if name in COLORS:
            color = full_hex(value)
            local = re.fullmatch(r"url\(#[^)]+\)", color)
            if color not in {"none", "transparent"} and color not in palette and not local:
                yield f"cor fora da paleta em <{tag}>: {name}={value[:40]}"


def check_tree(root: ET.Element, palette: set[str]) -> Iterator[str]:
    ids = {node.get("id") for node in root.iter()}

    def walk(node: ET.Element, filled: bool, visible: bool) -> Iterator[str]:
        tag = node.tag.removeprefix(SVG)
        if tag.lower().endswith("script"):
            yield "script no SVG"
        elif tag.lower().endswith("}image") or tag.lower() == "image":
            yield "imagem embutida ou ligada com <image>; SVG de marca é só vetor"
        elif tag not in ELEMENTS or not node.tag.startswith(SVG):
            yield f"elemento não aceito: <{tag[:40]}>"
        yield from check_attributes(node, tag, ids, palette)
        filled = filled or "fill" in node.attrib
        visible = visible and tag not in HIDDEN
        if visible and not filled and tag in SHAPES - {"line"}:
            yield f"cor fora da paleta em <{tag}>: sem fill, sai preto"
        for child in node:
            yield from walk(child, filled, visible)

    yield from walk(root, False, True)


def check_svg(path: Path, size: object, palette: set[str]) -> Iterator[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        yield f"SVG inválido: não é texto UTF-8 legível ({exc})"
        return
    # Barra DTD e entidade antes do parser, que as expandiria; folha de estilo é referência externa.
    if re.search(r"<!DOCTYPE|<!ENTITY|<\?(?!xml\s)", text, re.I):
        yield "SVG inválido: DOCTYPE, entidade ou instrução de processamento não é aceito"
        return
    try:
        root = ET.fromstring(text)  # noqa: S314 - sem DTD nem entidade, barradas acima
    except ET.ParseError as exc:
        yield f"SVG inválido: {exc}"
        return
    if root.tag != SVG + "svg":
        yield "SVG inválido: a raiz não é <svg> com o xmlns do SVG"
        return
    yield from check_tree(root, palette)
    try:
        box = [float(part) for part in re.split(r"[\s,]+", root.get("viewBox", "").strip())]
    except ValueError:
        box = []
    if len(box) != 4 or not all(map(math.isfinite, box)) or min(box[2:]) <= 0:
        yield "sem viewBox válido"
        return
    want = [size.get("largura"), size.get("altura")] if isinstance(size, dict) else None
    if want != box[2:]:
        yield f"medida diferente: o manifesto diz {want}, o viewBox diz {box[2:]}"
    for key, side in zip(("width", "height"), box[2:], strict=True):
        if root.get(key) != f"{side:g}":
            yield f"medida diferente: {key}={root.get(key)}, o viewBox diz {side:g}"


def jpeg_size(data: bytes) -> list[int] | None:
    """Largura e altura escritas no próprio JPEG; None se não for um."""
    at = 2 if data.startswith(b"\xff\xd8\xff") else len(data)
    while at + 9 <= len(data) and data[at] == 0xFF:
        if 0xC0 <= data[at + 1] <= 0xCF and data[at + 1] not in (0xC4, 0xC8, 0xCC):
            return [int.from_bytes(data[at + n : at + n + 2], "big") for n in (7, 5)]
        at += 2 + int.from_bytes(data[at + 2 : at + 4], "big")
    return None


def check_jpeg(path: Path, size: object) -> Iterator[str]:
    found = jpeg_size(path.read_bytes())
    want = [size.get("largura"), size.get("altura")] if isinstance(size, dict) else None
    if found is None:
        yield "JPEG inválido"
    elif found != want:
        yield f"medida diferente: o manifesto diz {want}, a imagem diz {found}"


def check_entry(folder: Path, entry: dict, palette: set[str]) -> Iterator[str]:
    for field in FIELDS:
        if entry.get(field) in (None, "", {}):
            yield f"campo faltando no manifesto: {field}"
    state = entry.get("validacao")
    if not isinstance(state, dict) or state.get("estado") not in STATES or not state.get("como"):
        yield f"validacao precisa de como e de estado, um de {sorted(STATES)}"
    where = entry.get("caminho")
    if not isinstance(where, str) or not where:
        return
    path = folder / where
    if "\\" in where or ":" in where or where.startswith("/") or ".." in PurePosixPath(where).parts:
        yield "caminho precisa ser relativo e ficar dentro da pasta"
    elif not path.resolve().is_relative_to(folder.resolve()):
        yield "caminho leva para fora da pasta"
    elif not path.is_file():
        yield "arquivo ausente"
    elif entry.get("formato") == "jpg" and path.suffix == ".jpg":
        yield from check_jpeg(path, entry.get("dimensoes"))
    elif entry.get("formato") != "svg" or path.suffix != ".svg":
        yield "formato sem conferência: só svg e jpg, com a extensão igual"
    else:
        yield from check_svg(path, entry.get("dimensoes"), palette)


def validate(folder: Path) -> tuple[int, list[str]]:
    """Quantos assets foram conferidos e os problemas, sempre na mesma ordem."""
    manifest, tokens = load(folder / MANIFEST), load(folder / TOKENS)
    colors = tokens.get("paleta")
    if not isinstance(colors, dict) or not colors:
        raise SetupError(f"{TOKENS} sem paleta")
    palette = {str(color).lower() for color in colors.values()}
    entries, blocked = manifest.get("assets"), manifest.get("bloqueados", [])
    if not isinstance(entries, list) or not entries or not isinstance(blocked, list):
        raise SetupError(f"{MANIFEST} sem a lista assets")
    if not all(isinstance(entry, dict) for entry in [*entries, *blocked]):
        raise SetupError(f"{MANIFEST} tem item que não é objeto")

    problems = []
    for field, items in (("id", [*entries, *blocked]), ("caminho", entries)):
        seen = [str(item[field]) for item in items if item.get(field)]
        problems += [f"{v}: {field} repetido" for v in sorted(set(seen)) if seen.count(v) > 1]
    for entry in entries:
        label = entry.get("caminho") or entry.get("id") or "item sem caminho"
        problems += [f"{label}: {text}" for text in check_entry(folder, entry, palette)]
    listed = {str(entry.get("caminho")) for entry in entries} | {MANIFEST, TOKENS}
    found = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if not p.is_dir()}
    problems += [f"{name}: arquivo fora do manifesto" for name in sorted(found - listed)]
    return len(entries), problems


def main(argv: list[str] | None = None) -> int:
    summary, _, details = __doc__.partition("\n\n")
    parser = argparse.ArgumentParser(
        description=summary, epilog=details, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--assets", default=REPO / "assets", type=Path, metavar="PASTA")
    args = parser.parse_args(argv)
    try:
        count, problems = validate(args.assets)
    except SetupError as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem)
    print(f"{count} assets no manifesto, {len(problems)} problema(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
