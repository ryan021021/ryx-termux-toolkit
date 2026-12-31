"""Guarda a organização do repositório: docs/engineering/REPOSITORY_STRUCTURE.md."""

import ast
import re
import subprocess
import unittest
from pathlib import Path

from ryx.dashboard import panel
from tests.helpers import REPO

SRC = REPO / "src" / "ryx"
STRUCTURE = REPO / "docs" / "engineering" / "REPOSITORY_STRUCTURE.md"

ROOT = {
    ".editorconfig", ".gitattributes", ".githooks", ".github", ".gitignore", "CHANGELOG.md",
    "CLAUDE.md", "CODE_OF_CONDUCT.md", "CONTRIBUTING.md", "LICENSE", "README.md", "README.en.md",
    "SECURITY.md", "apps", "assets", "bootstrap.sh", "config", "docs", "install.sh",
    "pyproject.toml", "scripts", "src", "templates", "tests", "uninstall.sh",
}  # fmt: skip

# De baixo para cima: cada grupo só importa dos que vêm antes dele.
LAYERS = (
    "core", "work", "host", "network", "shop", "ai", "ops", "dashboard", "terminal", "desktop",
    "modules",
)  # fmt: skip
ABOVE = (*LAYERS, "cli")

# Passou disso, o arquivo tem mais de um assunto: divida. Não há exceção, e a ideia é não haver.
MAX_LINES = {".py": 600, ".js": 400}


def upward(src: Path) -> set[tuple[str, str]]:
    found = set()
    for path in src.glob("*/**/*.py"):
        group = path.relative_to(src).parts[0]
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module == "ryx":
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("ryx."):
                names = [node.module.split(".")[1]]
            elif isinstance(node, ast.Import):
                names = [a.name.split(".")[1] for a in node.names if a.name.startswith("ryx.")]
            for other in names:
                if other in ABOVE and ABOVE.index(other) > ABOVE.index(group):
                    found.add((f"{group}/{path.stem}", other))
    return found


def loaded(body: list[ast.stmt]) -> list[ast.stmt]:
    """O que roda ao carregar o módulo: fora de função, de classe e de `if TYPE_CHECKING`."""
    found = []
    for node in body:
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
            continue
        found.append(node)
        for part in ("body", "orelse", "finalbody"):
            if isinstance(node, (ast.If, ast.Try, ast.With)):
                found += loaded(getattr(node, part, []))
    return found


def imports(src: Path) -> dict[str, set[str]]:
    """Módulo → módulos do ryx que ele carrega junto."""
    files = {}
    for path in src.rglob("*.py"):
        parts = path.relative_to(src.parent).with_suffix("").parts
        files[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    graph = {}
    for name, path in files.items():
        found = set()
        for node in loaded(ast.parse(path.read_text(encoding="utf-8")).body):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("ryx"):
                inside = {f"{node.module}.{alias.name}" for alias in node.names}
                found |= (inside & files.keys()) or {node.module}
        graph[name] = found - {name}
    return graph


def circles(graph: dict[str, set[str]]) -> list[str]:
    """Tira quem não depende de mais ninguém até sobrar só quem depende em círculo."""
    left = {name: set(uses) for name, uses in graph.items()}
    while free := {name for name, uses in left.items() if not uses & left.keys()}:
        left = {name: uses for name, uses in left.items() if name not in free}
    return sorted(left)


def tracked() -> list[str]:
    done = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, encoding="utf-8")
    return done.stdout.splitlines() if done.returncode == 0 else []


class StructureTest(unittest.TestCase):
    def test_raiz_so_tem_o_que_e_do_repositorio(self):
        files = tracked()
        if not files:
            self.skipTest("fora de um repositório git")
        self.assertEqual({name.split("/")[0] for name in files} - ROOT, set())

    def test_modulo_novo_entra_num_grupo(self):
        self.assertEqual(
            {p.name for p in SRC.glob("*.py")}, {"__init__.py", "__main__.py", "cli.py"}
        )
        groups = {p.parent.name for p in SRC.glob("*/__init__.py")}
        self.assertEqual(groups, set(LAYERS))
        text = STRUCTURE.read_text(encoding="utf-8")
        for group in groups:
            with self.subTest(group):
                self.assertIn(f"`{group}/`", text)
                self.assertTrue(
                    ast.get_docstring(ast.parse((SRC / group / "__init__.py").read_text("utf-8")))
                )

    def test_grupo_nao_importa_de_cima(self):
        self.assertEqual(
            upward(SRC), set(), "import para cima: leve a função para o grupo de baixo"
        )

    def test_nenhum_modulo_importa_em_circulo(self):
        self.assertEqual(circles(imports(SRC)), [])
        self.assertEqual(circles({"a": {"b"}, "b": {"a"}, "c": {"a"}, "d": set()}), ["a", "b", "c"])

    def test_nenhum_arquivo_vira_gigante(self):
        big = []
        for kind, limit in MAX_LINES.items():
            for path in SRC.rglob(f"*{kind}"):
                lines = len(path.read_text(encoding="utf-8").splitlines())
                if lines > limit:
                    big.append(f"{path.relative_to(REPO).as_posix()}: {lines} de {limit}")
        self.assertEqual(big, [], "divida por assunto; veja docs/engineering/EXTENDING.md")

    def test_a_pagina_carrega_os_scripts_na_ordem_da_lista(self):
        page = (SRC / "static" / "panel.html").read_text(encoding="utf-8")
        self.assertEqual(tuple(re.findall(r'<script src="/([^"]+)"', page)), panel.SCRIPTS)

    def test_teste_de_unidade_mora_no_grupo_do_codigo(self):
        unit = REPO / "tests" / "unit"
        self.assertEqual({p.name for p in unit.glob("*.py")}, {"__init__.py"})
        folders = {p.parent.name for p in unit.glob("*/test_*.py")}
        self.assertEqual(folders - set(LAYERS), {"project"})
        for folder in folders:  # sem ele a descoberta pula a pasta calada
            self.assertTrue((unit / folder / "__init__.py").is_file(), folder)

    def test_todo_script_esta_no_indice(self):
        text = (REPO / "scripts" / "README.md").read_text(encoding="utf-8")
        listed = set(re.findall(r"`([\w-]+\.(?:py|sh))` \|", text))
        real = {p.name for p in (REPO / "scripts").iterdir() if p.suffix in (".py", ".sh")}
        self.assertEqual(listed, real)

    def test_docs_tem_pasta_por_assunto_e_nenhum_link_quebrado(self):
        docs = REPO / "docs"
        self.assertEqual({p.name for p in docs.glob("*.md")}, {"README.md"})
        broken = []
        for path in [*REPO.glob("*.md"), *docs.rglob("*.md"), REPO / "scripts" / "README.md"]:
            for link in re.findall(r"\]\(([^)#\s]+)", path.read_text(encoding="utf-8")):
                if not re.match(r"[a-z]+:|/", link) and not (path.parent / link).exists():
                    broken.append(f"{path.relative_to(REPO)}: {link}")
        self.assertEqual(broken, [])


if __name__ == "__main__":
    unittest.main()
