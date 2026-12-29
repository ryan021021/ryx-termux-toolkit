"""Pacote gerado, conferido, extraído e instalado: atualização, interrupção, remoção e recuperação.

O pip é falso (só registra o que recebeu): a instalação real pelo pip precisa de rede e roda no CI.
"""

import json
import os
import shutil
import sys
import tarfile
import venv
from pathlib import Path

from tests.installer.test_build_release import make_repo, run_build
from tests.installer.test_scripts import GIT, SH, ScriptTestCase, tree_hashes, unittest

FAKE_PIP = """
import json, os, sys
from pathlib import Path
source = Path(sys.argv[-1])
found = source.rglob("*") if source.is_dir() else []
files = sorted(p.relative_to(source).as_posix() for p in found)
with open(os.environ["FAKE_PIP_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "files": files}) + "\\n")
sys.exit(int(os.environ.get("FAKE_PIP_EXIT", "0")))
"""
# Mata o processo com SIGKILL logo antes da enésima troca de arquivo.
KILLER = """
import os, signal
limit = int(os.environ.get("KILL_AT", "0"))
real, calls = os.replace, [0]
def replace(*args, **kwargs):
    calls[0] += 1
    if calls[0] == limit:
        os.kill(os.getpid(), signal.SIGKILL)
    return real(*args, **kwargs)
if limit:
    os.replace = replace
"""
MINIMAL = "templates/themes/minimal.bash"


@unittest.skipUnless(SH and GIT, "sh e git indisponíveis")
class PackageTestCase(ScriptTestCase):
    def setUp(self):
        super().setUp()
        repo = make_repo(self.root / "origem")
        done = run_build("--repo", str(repo), "--out", str(self.root / "dist"))
        self.assertEqual(done.returncode, 0, done.stderr)
        with tarfile.open(next((self.root / "dist").glob("*.tar.gz"))) as package:
            package.extractall(self.root / "extraido", filter="data")
        self.pkg = next((self.root / "extraido").iterdir())
        fakes = self.root / "falsos"
        (fakes / "pip").mkdir(parents=True)
        (fakes / "pip" / "__init__.py").write_text("")
        (fakes / "pip" / "__main__.py").write_text(FAKE_PIP, encoding="utf-8")
        (fakes / "sitecustomize.py").write_text(KILLER, encoding="utf-8")
        self.pip_log = self.root / "pip.log"
        self.env["FAKE_PIP_LOG"] = str(self.pip_log)
        self.env["PYTHONPATH"] = os.pathsep.join([str(fakes), str(self.pkg / "src")])
        self.env["TMPDIR"] = self.root.as_posix()

    def install(self, *args, env=None):
        return self.sh(
            (self.pkg / "install.sh").as_posix(), "--skip-doctor", *args, env=env, cwd=self.root
        )

    def copy_only(self, env=None):
        code, out, err = self.install("--no-pip", env=env)
        self.assertEqual(code, 0, out + err)
        return out

    def uninstall(self, *args, env=None):
        script = (self.pkg / "uninstall.sh").as_posix()
        return self.sh(script, *args, env=env, cwd=self.root)

    def verify(self):
        return self.sh((self.pkg / "scripts" / "verify-install.sh").as_posix(), cwd=self.root)

    def pip_calls(self):
        return [json.loads(line) for line in self.pip_log.read_text(encoding="utf-8").splitlines()]


class PipTest(PackageTestCase):
    def test_no_venv_nao_usa_user_e_fora_dele_usa(self):
        folder = self.root / "venv"
        venv.create(folder, with_pip=False)
        inside = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        base = getattr(sys, "_base_executable", sys.executable)
        for python, expected in ((inside, False), (Path(base), True)):
            with self.subTest(python=str(python)):
                code, out, err = self.install(env={"PYTHON": python.as_posix()})
                self.assertEqual(code, 0, out + err)
                self.assertEqual("--user" in self.pip_calls()[-1]["argv"], expected)

    def test_build_velho_na_pasta_de_origem_nao_entra_no_pacote_instalado(self):
        old = self.pkg / "build" / "lib" / "ryx" / "modules"
        old.mkdir(parents=True)
        (old / "removido.py").write_text("")
        (self.pkg / "src" / "ryx_termux_toolkit.egg-info").mkdir()
        before = tree_hashes(self.pkg)
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        files = self.pip_calls()[-1]["files"]
        self.assertIn("src/ryx/cli.py", files)
        self.assertIn("pyproject.toml", files)
        self.assertFalse([f for f in files if f.startswith("build") or "egg-info" in f], files)
        self.assertEqual(tree_hashes(self.pkg), before)
        self.assertEqual(list(self.root.glob("ryx-pip.*")), [], "cópia temporária sobrou")

    def test_sem_tmpdir_usa_a_pasta_temporaria_do_termux(self):
        prefix = self.root / "usr"
        (prefix / "tmp").mkdir(parents=True)
        code, out, err = self.install(env={"TMPDIR": "", "PREFIX": prefix.as_posix()})
        self.assertEqual(code, 0, out + err)
        copia = Path(self.pip_calls()[-1]["argv"][-1])
        self.assertEqual(copia.parent.parent, prefix / "tmp")
        self.assertEqual(list((prefix / "tmp").iterdir()), [], "cópia temporária sobrou")

    def test_pip_que_falha_nao_toca_na_instalacao_que_existe(self):
        self.copy_only()
        before = tree_hashes(self.data)
        (self.pkg / MINIMAL).write_text("PS1=novo\n")
        code, _, err = self.install(env={"FAKE_PIP_EXIT": "1"})
        self.assertEqual(code, 1)
        self.assertIn("o pip falhou", err)
        self.assertEqual(tree_hashes(self.data), before)
        self.assertEqual(list(self.root.glob("ryx-pip.*")), [])

    def test_ryx_que_nao_abre_ou_e_de_outra_versao_reprova_a_instalacao(self):
        code, out, _ = self.install()
        self.assertEqual(code, 0)
        self.assertIn("versão conferida: ryx 0.1.0", out)
        init = self.pkg / "src" / "ryx" / "__init__.py"
        other = self.root / "outro"
        shutil.copytree(self.pkg / "src", other)
        path = os.pathsep.join([str(other), self.env["PYTHONPATH"]])
        init.write_text('__version__ = "0.1.1"\n')
        code, _, err = self.install(env={"PYTHONPATH": path})
        self.assertEqual(code, 1)
        self.assertIn("ryx 0.1.0", err)
        self.assertIn("esperado 0.1.1", err)
        (self.pkg / "src" / "ryx" / "cli.py").write_text("import nao_existe\n")
        code, _, err = self.install()
        self.assertEqual(code, 1)
        self.assertIn("não abre", err)

    def test_dry_run_mostra_o_pip_e_nao_chama(self):
        code, out, _ = self.install("--dry-run")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"\[simulação\] .* -m pip install ")
        self.assertFalse(self.pip_log.exists())
        self.assertFalse(self.ryx_home.exists())

    def test_uninstall_repassa_break_system_packages_e_so_ele(self):
        args = "--no-build-isolation --break-system-packages"
        self.assertEqual(self.uninstall(env={"RYX_PIP_ARGS": args})[0], 0)
        argv = ["uninstall", "-y", "--break-system-packages", "ryx-termux-toolkit"]
        self.assertEqual(self.pip_calls()[-1]["argv"], argv)
        self.assertEqual(self.uninstall()[0], 0)
        self.assertEqual(self.pip_calls()[-1]["argv"], ["uninstall", "-y", "ryx-termux-toolkit"])

    def test_pip_que_nao_remove_e_dito_e_o_purge_continua(self):
        self.copy_only()
        code, out, err = self.uninstall("--purge", "--yes", env={"FAKE_PIP_EXIT": "1"})
        self.assertEqual(code, 1)
        self.assertIn("o pip não removeu o pacote", err)
        self.assertIn("remoção incompleta", out)
        self.assertFalse(self.data.exists())


class UpgradeTest(PackageTestCase):
    def test_atualizar_troca_o_que_e_do_ryx_e_deixa_igual_a_instalacao_nova(self):
        self.copy_only()
        (self.pkg / MINIMAL).write_text("PS1=novo\n")
        (self.pkg / "templates/themes/minimal.zsh").unlink()
        (self.pkg / "templates/novo").mkdir()
        (self.pkg / "templates/novo/a.sh").write_text("a\n")
        out = self.copy_only()
        self.assertIn("apagado (saiu desta versão): templates/themes/minimal.zsh", out)
        upgraded = tree_hashes(self.data)
        shutil.rmtree(self.data)
        self.copy_only()
        self.assertEqual(upgraded, tree_hashes(self.data))
        self.assertEqual(self.verify()[0], 0)

    def test_arquivo_que_voce_mudou_ganha_copia_antes_de_ser_trocado(self):
        self.copy_only()
        mine = self.data / MINIMAL
        for count, text in enumerate(("meu 1\n", "meu 2\n"), start=1):
            mine.write_text(text)
            code, out, _ = self.install("--no-pip", "--dry-run")
            self.assertEqual(code, 0)
            self.assertIn("[simulação] guardar o seu", out)
            self.assertEqual(mine.read_text(), text)
            self.assertIn("tinha mudado; guardei em", self.copy_only())
            self.assertEqual(mine.read_bytes(), (self.pkg / MINIMAL).read_bytes())
            suffix = ".ryx-bak" if count == 1 else ".ryx-bak2"
            self.assertEqual(mine.with_name(mine.name + suffix).read_text(), text)
        self.assertEqual(self.uninstall("--no-pip", "--purge", "--yes")[0], 0)
        left = sorted(p.name for p in self.data.rglob("*") if p.is_file())
        self.assertEqual(left, ["minimal.bash.ryx-bak", "minimal.bash.ryx-bak2"])

    @unittest.skipIf(os.name == "nt", "symlink exige privilégio no Windows")
    def test_link_no_lugar_do_arquivo_ou_da_pasta_nao_e_atravessado(self):
        self.copy_only()
        target = self.root / "dotfile"
        target.write_text("precioso\n")
        link = self.data / MINIMAL
        link.unlink()
        link.symlink_to(target)
        self.copy_only()
        self.assertEqual(target.read_text(), "precioso\n")
        self.assertFalse(link.is_symlink())
        self.assertTrue(link.with_name("minimal.bash.ryx-bak").is_symlink())
        outside = self.root / "temas"
        (self.data / "templates/themes").rename(outside)
        (self.data / "templates/themes").symlink_to(outside)
        (self.pkg / MINIMAL).write_text("PS1=novo\n")
        before = tree_hashes(outside)
        code, _, err = self.install("--no-pip")
        self.assertEqual(code, 1)
        self.assertIn("é um link", err)
        self.assertEqual(tree_hashes(outside), before)

    def test_arquivo_que_saiu_da_versao_mas_voce_mudou_fica(self):
        self.copy_only()
        (self.data / MINIMAL).write_text("meu\n")
        (self.pkg / MINIMAL).unlink()
        self.assertIn("mantido (saiu desta versão, mas você mudou)", self.copy_only())
        self.assertEqual((self.data / MINIMAL).read_text(), "meu\n")


@unittest.skipIf(os.name == "nt", "sinais e limites POSIX")
class InterruptTest(PackageTestCase):
    def change_everything(self):
        for file in self.pkg.glob("templates/*/*"):
            file.write_text(file.read_text() + "# versão nova\n")

    def test_morte_em_qualquer_ponto_e_visivel_e_se_recupera(self):
        self.copy_only()
        old = tree_hashes(self.data)
        self.change_everything()
        shutil.copytree(self.data, self.root / "antes")
        self.copy_only()
        new = tree_hashes(self.data)
        self.assertNotEqual(old, new)
        steps = 0
        while True:
            steps += 1
            shutil.rmtree(self.data)
            shutil.copytree(self.root / "antes", self.data)
            code, _, _ = self.install("--no-pip", env={"KILL_AT": str(steps)})
            if code == 0:
                break
            with self.subTest(troca=steps):
                if steps > 1:  # antes da primeira troca nada mudou ainda
                    code, out, _ = self.verify()
                    self.assertEqual(code, 1)
                    self.assertIn("foi interrompida", out)
                self.copy_only()
                self.assertEqual(tree_hashes(self.data), new)
        self.assertGreater(steps, 7, "o teste não chegou a interromper as cópias")

    def test_instalacao_interrompida_pode_ser_removida(self):
        for step in (2, 5, 9):
            with self.subTest(troca=step):
                code, _, err = self.install("--no-pip", env={"KILL_AT": str(step)})
                self.assertEqual(code, 1)
                self.assertIn("rode o install.sh de novo", err)
                code, out, _ = self.uninstall("--no-pip", "--purge", "--yes")
                self.assertEqual(code, 0, out)
                self.assertFalse(self.data.exists(), out)

    def test_sem_espaco_para_gravar_falha_claro_e_se_recupera(self):
        big = self.pkg / "config" / "default.toml"
        big.write_text(big.read_text() + "# enchimento\n" * 20000)
        script = f'ulimit -f 64; exec sh "{self.pkg.as_posix()}/install.sh" --no-pip --skip-doctor'
        wrapper = self.root / "limite.sh"
        wrapper.write_text(script)
        code, _, err = self.sh(wrapper.as_posix())
        self.assertEqual(code, 1)
        self.assertIn("erro: File too large", err)
        self.assertNotIn("Traceback", err)
        self.assertFalse((self.data / "config" / "default.toml").exists())
        self.copy_only()
        self.assertEqual(self.verify()[0], 0)


class RemovalTest(PackageTestCase):
    def shell_install(self, *args):
        done = self.ryx("shell", "install", "--apply", *args)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_bloco_no_zshrc_tambem_sai_como_a_ajuda_promete(self):
        originals = {name: f"# {name}\n" for name in (".bashrc", ".zshrc")}
        for name, text in originals.items():
            (self.home / name).write_text(text)
        self.copy_only()
        self.shell_install("--shell", "zsh")
        self.shell_install()
        _, out, _ = self.uninstall("--no-pip", "--dry-run")
        self.assertEqual(out.count("remover bloco de"), 2, out)
        self.assertEqual(self.uninstall("--no-pip")[0], 0)
        for name, text in originals.items():
            self.assertEqual((self.home / name).read_text(), text)

    def test_config_quebrada_nao_impede_a_remocao_e_o_que_sobrou_e_dito(self):
        self.copy_only()
        self.shell_install()
        config = self.ryx_home / "config" / "config.toml"
        config.parent.mkdir(exist_ok=True)
        config.write_text("[core")
        code, out, err = self.uninstall("--purge", "--yes")
        self.assertEqual(code, 1)
        self.assertIn(f"continua em {self.home.as_posix()}/.bashrc", err)
        self.assertIn("remoção incompleta", out)
        self.assertEqual(self.pip_calls()[-1]["argv"][0], "uninstall")
        self.assertFalse(self.data.exists())
        self.assertEqual(config.read_text(), "[core")

    def test_config_quebrada_sem_bloco_no_shell_remove_tudo(self):
        self.copy_only()
        config = self.ryx_home / "config" / "config.toml"
        config.parent.mkdir(exist_ok=True)
        config.write_text("[core")
        code, out, _ = self.uninstall("--purge", "--yes")
        self.assertEqual(code, 0, out)

    def test_pares_do_mesh_no_authorized_keys_sao_avisados_e_nao_mexidos(self):
        keys = self.home / ".ssh" / "authorized_keys"
        keys.parent.mkdir()
        text = "# >>> ryx mesh >>>\nrestrict ssh-ed25519 AAAA\n# <<< ryx mesh <<<\n"
        keys.write_text(text)
        code, out, _ = self.uninstall("--no-pip")
        self.assertEqual(code, 0)
        self.assertIn("há pares do mesh", out)
        self.assertEqual(keys.read_text(), text)


if __name__ == "__main__":
    unittest.main()
