"""Guarda a organização do repositório: docs/engineering/REPOSITORY_STRUCTURE.md."""

import ast
import re
import subprocess
import unittest
from pathlib import Path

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
    "core", "work", "network", "host", "shop", "ai", "dashboard", "terminal", "desktop", "modules",
)  # fmt: skip

# O que já importava de cima quando a ordem foi escrita. A lista só pode diminuir.
UPWARD = {
    ("core/config", "work"),  # os nomes de perfil são do agendador
    ("work/taskqueue", "network"),  # a fila grava o que saiu para outro aparelho
    ("network/fleet", "host"),
    ("network/joining", "host"),
    ("network/joining", "modules"),
    ("network/mesh_help", "ai"),  # um aparelho pensa pelo outro (ADR-0021)
    ("host/always", "ai"),  # o vigia confere tudo o que fica no ar (ADR-0024)
    ("host/always", "modules"),
    ("host/always", "shop"),
    ("host/files", "ai"),
    ("host/guard", "ai"),
    ("ai/bot", "dashboard"),  # o bot de controle lê o mesmo que o painel (ADR-0015)
    ("ai/bot", "modules"),
    ("dashboard/panel_actions", "modules"),
    ("dashboard/panel_chat", "modules"),
    ("dashboard/panel_data", "modules"),
}


def upward(src: Path) -> set[tuple[str, str]]:
    found = set()
    for path in src.glob("*/*.py"):
        group = path.parent.name
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("ryx."):
                other = node.module.split(".")[1]
                if other in LAYERS and LAYERS.index(other) > LAYERS.index(group):
                    found.add((f"{group}/{path.stem}", other))
    return found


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
        found = upward(SRC)
        self.assertEqual(found - UPWARD, set(), "import novo para cima; mude o arquivo de grupo")
        self.assertEqual(UPWARD - found, set(), "já não existe: tire da lista")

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
