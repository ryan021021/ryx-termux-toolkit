"""scripts/build-release.py: pacote reproduzível, somas e recusa de cópia adulterada."""

import gzip
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import REPO

SCRIPT = REPO / "scripts" / "build-release.py"
GIT = shutil.which("git")
SOURCES = ("src", "templates", "config", "scripts", "pyproject.toml", "README.md", "LICENSE")
SOURCES += ("install.sh", "uninstall.sh", "bootstrap.sh", ".gitattributes", ".gitignore")


def git(repo, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    done = subprocess.run(  # noqa: S603
        ["git", *identity, "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return done.stdout.strip()


def make_repo(folder):
    """Repositório git novo com o que o pacote precisa (vale mesmo sem .git em volta)."""
    folder.mkdir()
    ignore = shutil.ignore_patterns("__pycache__", "*.egg-info")
    for name in SOURCES:
        source = REPO / name
        if source.is_dir():
            shutil.copytree(source, folder / name, ignore=ignore)
        else:
            shutil.copy(source, folder / name)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", ".")
    git(folder, "commit", "-q", "-m", "x")
    return folder


def run_build(*args, umask=None):
    return subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
        timeout=120,
        **({} if umask is None else {"umask": umask}),
    )


@unittest.skipUnless(GIT, "git indisponível")
class BuildTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = make_repo(self.root / "repo")

    def build(self, out, repo=None, **kwargs):
        folder = self.root / out
        done = run_build("--repo", str(repo or self.repo), "--out", str(folder), **kwargs)
        self.assertEqual(done.returncode, 0, done.stderr)
        return next(folder.glob("*.tar.gz")), done

    def test_mesmo_commit_da_os_mesmos_bytes_em_outro_clone_hora_e_umask(self):
        first, _ = self.build("a")
        time.sleep(1.1)
        clone = self.root / "clone"
        git(self.root, "clone", "-q", str(self.repo), str(clone))
        git(clone, "config", "tar.umask", "0077")
        extra = {} if os.name == "nt" else {"umask": 0o077}
        second, _ = self.build("b", clone, **extra)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.assertEqual((self.root / "a/SHA256SUMS").read_text().split()[1], first.name)

    def test_o_pacote_traz_o_commit_e_nao_a_pasta(self):
        commit = git(self.repo, "rev-parse", "HEAD")
        (self.repo / "segredo.txt").write_text("fora do git")
        (self.repo / "README.md").write_text("mudou sem commit")
        package, done = self.build("a")
        self.assertIn("mudança sem commit", done.stderr)
        self.assertIn("não tem a tag", done.stderr)
        with tarfile.open(package) as tar:
            names = tar.getnames()
            self.assertEqual(tar.pax_headers["comment"], commit)
            top = names[0].split("/")[0]
            readme = tar.extractfile(f"{top}/README.md").read()
            self.assertEqual(
                {(m.uid, m.gid, m.uname, m.gname) for m in tar.getmembers()}, {(0, 0, "", "")}
            )
        self.assertEqual({name.split("/")[0] for name in names}, {package.name[: -len(".tar.gz")]})
        self.assertNotIn(f"{top}/segredo.txt", names)
        self.assertEqual(readme, (REPO / "README.md").read_bytes())
        self.assertIn(f"{top}/install.sh", names)
        self.assertEqual(package.read_bytes()[4:10], b"\0\0\0\0\x02\xff", "cabeçalho gzip fixo")

    def test_versoes_diferentes_e_ref_inexistente_sao_recusadas(self):
        init = self.repo / "src/ryx/__init__.py"
        init.write_text('__version__ = "9.9.9"\n')
        git(self.repo, "commit", "-qam", "y")
        for args, message in (((), "versões diferentes"), (("--ref", "nao-existe"), "falhou")):
            with self.subTest(message=message):
                out = self.root / "x"
                done = run_build("--repo", str(self.repo), "--out", str(out), *args)
                self.assertEqual(done.returncode, 1)
                self.assertIn(message, done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                self.assertFalse(out.exists())

    def test_copia_adulterada_truncada_ou_ausente_e_recusada(self):
        package, _ = self.build("a")
        good = package.read_bytes()
        folder = str(package.parent)
        self.assertEqual(run_build("--check", folder).returncode, 0)
        # Adulteração que ainda extrai: só a soma mostra a diferença.
        raw = gzip.decompress(good)
        evil = gzip.compress(raw.replace(b"set -eu", b"set -e ", 1))
        flipped = bytearray(good)
        flipped[len(good) // 2] ^= 1
        for name, content in (("trocada", evil), ("um bit", bytes(flipped)), ("corte", good[:-1])):
            with self.subTest(name):
                package.write_bytes(content)
                done = run_build("--check", folder)
                self.assertEqual(done.returncode, 1)
                self.assertIn("NÃO CONFERE", done.stdout)
        package.unlink()
        done = run_build("--check", folder)
        self.assertEqual(done.returncode, 1)
        self.assertIn("FALTANDO", done.stdout)

    def test_somas_vazias_ou_malformadas_nunca_passam(self):
        folder = self.root / "s"
        folder.mkdir()
        self.assertEqual(run_build("--check", str(folder)).returncode, 1)
        (self.root / "fora").write_text("x")
        digest = hashlib.sha256(b"x").hexdigest()
        for text in ("", "\n", f"{digest}  ../fora\n", f"{digest}\n", "lixo\n"):
            with self.subTest(text=text):
                (folder / "SHA256SUMS").write_text(text)
                done = run_build("--check", str(folder))
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertNotIn("Traceback", done.stderr)

    @unittest.skipUnless(shutil.which("sha256sum") or shutil.which("shasum"), "sem sha256sum")
    def test_as_somas_valem_para_a_ferramenta_do_sistema(self):
        package, _ = self.build("a")
        tool = ["sha256sum"] if shutil.which("sha256sum") else ["shasum", "-a", "256"]
        for expected in (True, False):
            done = subprocess.run(  # noqa: S603
                [*tool, "-c", "SHA256SUMS"],
                cwd=package.parent,
                capture_output=True,
                check=False,
                timeout=30,
            )
            self.assertEqual(done.returncode == 0, expected)
            package.write_bytes(b"trocado")


if __name__ == "__main__":
    unittest.main()
