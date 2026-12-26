"""T5: sem --apply (ou sem --yes, na ação sensível) nada muda em disco. Varre antes e depois."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from ryx.cli import main
from tests.helpers import REPO, write


def snapshot(root: Path) -> dict[str, tuple]:
    found = {}
    for path in root.rglob("*"):
        info = path.lstat()
        body = path.read_bytes() if path.is_file() else b""
        found[str(path.relative_to(root))] = (info.st_mode, info.st_mtime_ns, body)
    return found


class DryRunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {
            "HOME": str(self.root / "home"),
            "RYX_HOME": str(self.root / "ryx"),
            "RYX_RESOURCES": str(REPO),
            "TERMUX_VERSION": "0.118",
            "PREFIX": "/data/data/com.termux/files/usr",
        }
        write(self.root / "home" / ".bashrc", "export A=1\n")
        write(self.root / "ryx" / "config" / "config.toml", '[worker]\nprofile = "worker"\n')

    def ryx(self, *argv):
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = main(argv, self.env, lambda _line: None)
        return code, err.getvalue()

    def test_nada_muda_sem_apply_e_sem_yes(self):
        config = str(self.root / "ryx" / "config" / "config.toml")
        for argv in (
            ("backup", "create", "--apply"),
            ("shell", "install", "--apply"),
            ("tasks", "submit", "checksum", "config.toml", "--apply"),
        ):
            self.assertEqual(self.ryx(*argv), (0, ""))
        write(self.root / "ryx" / "config" / "config.toml", '[worker]\nprofile = "worker"\n#x\n')
        queue = json.loads((self.root / "ryx" / "state" / "tasks.json").read_text("utf-8"))
        task = queue["tasks"][0]["id"]
        archive = str(next((self.root / "ryx" / "backups").glob("*.tar.gz")))
        to = ("--to", str(self.root / "out"))
        before = snapshot(self.root)
        for argv in (
            ("backup", "create"),
            ("backup", "create", "--path", config, "--yes"),
            ("backup", "verify", archive),
            ("backup", "restore", archive, *to),
            ("backup", "restore", archive, *to, "--overwrite", "--apply"),
            ("backup", "prune", "--apply"),
            ("shell", "status"),
            ("shell", "install", "--theme", "minimal"),
            ("shell", "uninstall", "--yes"),
            ("automation", "run", "backup-config"),
            ("automation", "run", "prune-backups", "--apply"),
            ("automation", "boot", "install", "--apply"),
            ("automation", "boot", "remove"),
            ("tasks", "submit", "validate-config", "config.toml"),
            ("tasks", "run"),
            ("tasks", "cancel", task),
            ("tasks", "show", task),
            ("ai", "propose", "checksum config.toml"),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(self.ryx(*argv), (0, ""))
                self.assertEqual(snapshot(self.root), before)


if __name__ == "__main__":
    unittest.main()
