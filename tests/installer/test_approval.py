"""Contrato da v2.1 §21: plano, aprovação no terminal, origem, rollback e lista antes de remover.

A aprovação roda num pseudoterminal de verdade; o pip é falso, como em test_upgrade.
"""

import os
import signal
import subprocess
import sys
import threading
import time

from tests.installer.test_scripts import REPO, SH, ScriptTestCase, tree_hashes, unittest
from tests.installer.test_upgrade import MINIMAL, PackageTestCase

QUESTION = "Aplicar este plano?"


@unittest.skipIf(os.name == "nt", "pseudoterminal POSIX")
class ApprovalTest(PackageTestCase):
    @staticmethod
    def drain(master):
        """Lê o eco, como todo terminal faz. No macOS, sem isso, o processo não termina de sair."""
        try:
            while os.read(master, 1024):
                pass
        except OSError:  # no Linux, o fim do terminal chega como EIO
            pass

    def on_terminal(self, *args, typed=b"", sinal=None):
        """Roda o install.sh com um terminal na entrada; digita depois de a pergunta aparecer."""
        import pty

        master, slave = pty.openpty()
        reader = threading.Thread(target=self.drain, args=(master,), daemon=True)
        reader.start()
        err_path = self.root / "terminal.err"
        try:
            with err_path.open("wb") as err_file:
                proc = subprocess.Popen(  # noqa: S603
                    [SH, (self.pkg / "install.sh").as_posix(), "--skip-doctor", *args],
                    env=self.env,
                    cwd=self.root,
                    stdin=slave,
                    stdout=subprocess.PIPE,
                    stderr=err_file,
                    text=True,
                    encoding="utf-8",
                    start_new_session=True,
                )
            try:
                if typed or sinal:
                    deadline = time.monotonic() + 60
                    while QUESTION not in err_path.read_text(encoding="utf-8"):
                        if proc.poll() is not None or time.monotonic() > deadline:
                            self.fail("o install.sh não perguntou: " + err_path.read_text())
                        time.sleep(0.05)
                    if sinal:
                        os.killpg(proc.pid, sinal)
                    else:
                        os.write(master, typed)
                out, _ = proc.communicate(timeout=60)
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.communicate()
        finally:
            os.close(slave)  # era o último: a leitura do outro lado acaba
            reader.join(10)
            os.close(master)
        return proc.returncode, out, err_path.read_text(encoding="utf-8")

    def snapshot(self):
        """Tudo o que existe na pasta do teste, menos a saída capturada."""
        files = tree_hashes(self.root)
        files.pop("terminal.err", None)
        return files, sorted(str(p) for p in self.root.rglob("*") if p.is_dir())

    def test_recusar_nao_muda_nada_em_disco(self):
        for typed in (b"n\n", b"\n", b"talvez\n", b"simbora\n", b"\x04"):
            with self.subTest(typed=typed):
                before = self.snapshot()
                code, out, err = self.on_terminal(typed=typed)
                self.assertEqual(code, 1)
                self.assertIn("plano:", out)
                self.assertIn("-m pip install", out)
                self.assertIn("cancelado; nada foi alterado", err)
                self.assertEqual(self.snapshot(), before)

    def test_recusar_a_atualizacao_deixa_a_instalacao_como_estava(self):
        self.copy_only()
        (self.data / MINIMAL).write_text("meu\n")
        (self.pkg / MINIMAL).write_text("PS1=novo\n")
        before = self.snapshot()
        code, out, _ = self.on_terminal(typed=b"n\n")
        self.assertEqual(code, 1)
        self.assertIn("atualizar por cima de: ryx 0.1.0", out)
        self.assertIn(f"guardar o seu {MINIMAL}", out)
        self.assertEqual(self.snapshot(), before)

    def test_ctrl_c_na_pergunta_nao_muda_nada(self):
        before = self.snapshot()
        code, _, _ = self.on_terminal(sinal=signal.SIGINT)
        self.assertNotEqual(code, 0)
        self.assertEqual(self.snapshot(), before)

    def test_resposta_afirmativa_instala(self):
        for typed in (b"s\n", b"Sim\n", b"y\n"):
            with self.subTest(typed=typed):
                code, out, err = self.on_terminal(typed=typed)
                self.assertEqual(code, 0, out + err)
                self.assertIn("versão conferida: ryx 0.1.0", out)
                self.assertTrue((self.data / ".ryx-manifest").is_file())

    def test_yes_nao_pergunta_e_dry_run_ganha_do_yes(self):
        code, out, err = self.on_terminal("--yes", "--dry-run")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn(QUESTION, err)
        self.assertFalse(self.pip_log.exists())
        self.assertFalse(self.ryx_home.exists())
        code, out, err = self.on_terminal("--yes")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn(QUESTION, err)
        self.assertTrue((self.data / ".ryx-manifest").is_file())

    def test_sem_terminal_mostra_o_plano_avisa_e_segue(self):
        code, out, err = self.install()
        self.assertEqual(code, 0, out + err)
        self.assertNotIn(QUESTION, err)
        self.assertLess(out.index("plano:"), out.index("sem terminal na entrada"))
        self.assertLess(out.index("sem terminal na entrada"), out.index("versão conferida"))
        self.assertTrue((self.data / ".ryx-manifest").is_file())


class PlanTest(PackageTestCase):
    def refused(self, expected, **kwargs):
        """Problema que dá para ver antes tem de parar antes do pip."""
        code, out, err = self.install(**kwargs)
        self.assertEqual(code, 1, out + err)
        self.assertIn(expected, err)
        self.assertFalse(self.pip_log.exists(), "o pip rodou")

    def test_plano_mostra_sistema_shell_origem_e_o_que_nao_toca(self):
        code, out, _ = self.install("--dry-run", env={"SHELL": "/bin/zsh"})
        self.assertEqual(code, 0)
        self.assertRegex(out, r"\[simulação\] sistema: .+; shell: /bin/zsh")
        self.assertIn("[simulação] origem: ryx 0.1.0\n", out)
        self.assertIn("não mexe em: config do shell", out)
        self.assertNotIn("pronto.", out)

    def test_termux_e_reconhecido_pela_versao_ou_pelo_prefixo_e_nao_usa_user(self):
        prefix = "/data/data/com.termux/files/usr"
        base = getattr(sys, "_base_executable", sys.executable)
        for env in ({"TERMUX_VERSION": "0.118"}, {"PREFIX": prefix}):
            with self.subTest(env=env):
                env["PYTHON"] = base
                _, out, _ = self.install("--dry-run", env=env)
                self.assertIn("sistema: Termux", out)
                self.assertIn("-m pip install --upgrade", out)

    def test_origem_incompleta_ou_de_outro_projeto_para_antes_do_pip(self):
        for name in ("templates", "config"):
            (self.pkg / name).rename(self.root / name)
        self.refused("não estão na pasta de origem")
        project = self.pkg / "pyproject.toml"
        project.write_text(project.read_text().replace("ryx-termux-toolkit", "outro"))
        self.refused("não é o do ryx")

    def test_pasta_de_dados_que_nao_da_para_criar_para_antes_do_pip(self):
        self.ryx_home.write_text("sou um arquivo")
        self.refused("não é uma pasta")
        self.assertEqual(self.ryx_home.read_text(), "sou um arquivo")

    @unittest.skipIf(os.name == "nt", "symlink exige privilégio no Windows")
    def test_pasta_trocada_por_link_para_antes_do_pip(self):
        self.copy_only()
        outside = self.root / "temas"
        (self.data / "templates/themes").rename(outside)
        (self.data / "templates/themes").symlink_to(outside)
        self.refused("é um link")

    def test_senha_do_indice_nao_aparece_no_plano(self):
        args = "--index-url https://eu:segredo@indice.invalid/simple"
        code, out, err = self.install("--dry-run", env={"RYX_PIP_ARGS": args})
        self.assertEqual(code, 0)
        self.assertNotIn("segredo", out + err)
        self.assertIn("indice.invalid", out)


@unittest.skipIf(os.name == "nt", "sinais POSIX")
class InterruptedPipTest(PackageTestCase):
    def test_pip_interrompido_nao_deixa_temporarios_nem_toca_nos_dados(self):
        self.copy_only()
        before = tree_hashes(self.data)
        (self.root / "falsos/pip/__main__.py").write_text(
            "import tempfile, time\n"
            "tempfile.mkdtemp(prefix='pip-do-meio-')\n"
            "print('PIP-RODANDO', flush=True)\n"
            "time.sleep(60)\n"
        )
        proc = subprocess.Popen(  # noqa: S603
            [SH, (self.pkg / "install.sh").as_posix(), "--skip-doctor"],
            env=self.env,
            cwd=self.root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            start_new_session=True,
        )
        try:
            self.assertTrue(any("PIP-RODANDO" in line for line in proc.stdout))
            os.killpg(proc.pid, signal.SIGTERM)
            proc.communicate(timeout=30)
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
        self.assertEqual(proc.returncode, 130)
        self.assertEqual(list(self.root.rglob("pip-do-meio-*")), [])
        self.assertEqual(list(self.root.glob("ryx-pip.*")), [])
        self.assertEqual(tree_hashes(self.data), before)


class RollbackTest(PackageTestCase):
    def set_version(self, version):
        (self.pkg / "src/ryx/__init__.py").write_text(f'__version__ = "{version}"\n')

    def manifest(self):
        return (self.data / ".ryx-manifest").read_text(encoding="utf-8")

    def test_manifesto_guarda_a_origem_e_a_atualizacao_diz_para_onde_voltar(self):
        self.assertNotIn("voltar à versão anterior", self.copy_only())
        self.assertIn("# origem: ryx 0.1.0\n", self.manifest())
        self.set_version("0.2.0")
        out = self.copy_only()
        self.assertIn("voltar à versão anterior (ryx 0.1.0): rode o install.sh dela", out)
        self.assertIn("não voltam sozinhos", out)
        self.assertIn("# origem: ryx 0.2.0\n", self.manifest())

    def test_atualizar_manifesto_antigo_sem_origem(self):
        self.copy_only()
        lines = [line for line in self.manifest().splitlines() if "origem" not in line]
        (self.data / ".ryx-manifest").write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertIn("versão anterior (não registrada)", self.copy_only())
        self.assertIn("# origem: ryx 0.1.0\n", self.manifest())

    @unittest.skipIf(os.name == "nt", "sinais POSIX")
    def test_interrupcao_nao_perde_a_versao_anterior(self):
        self.copy_only()
        self.set_version("0.2.0")
        (self.pkg / MINIMAL).write_text("PS1=novo\n")
        code, _, err = self.install("--no-pip", env={"KILL_AT": "2"})
        self.assertEqual(code, 1)
        self.assertIn("da versão anterior (ryx 0.1.0)", err)
        self.assertIn("# incompleto", self.manifest())
        self.assertIn("voltar à versão anterior (ryx 0.1.0)", self.copy_only())

    def test_verify_acusa_pacote_e_recursos_de_versoes_diferentes(self):
        self.copy_only()
        self.assertEqual(self.verify()[0], 0)
        self.set_version("0.2.0")  # o pip trocou o pacote e a cópia não chegou a começar
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("são do ryx 0.1.0, mas o pacote é o ryx 0.2.0", out)

    def test_dry_run_do_purge_lista_cada_arquivo(self):
        self.copy_only()
        listed = {line.split("  ", 1)[1] for line in self.manifest().splitlines() if line[0] != "#"}
        code, out, _ = self.uninstall("--no-pip", "--purge", "--dry-run")
        self.assertEqual(code, 0)
        prefix = "[simulação] apagar "
        shown = {line[len(prefix) :] for line in out.splitlines() if line.startswith(prefix)}
        self.assertEqual(shown, listed)


@unittest.skipUnless(SH, "sh indisponível")
class CloneTest(ScriptTestCase):
    @unittest.skipUnless((REPO / ".git").exists(), "fora de um clone")
    def test_plano_mostra_o_commit_do_clone(self):
        sha = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        _, out, _ = self.sh("install.sh", "--dry-run", "--no-pip")
        self.assertIn(f"origem: ryx 0.1.0, commit {sha}", out)


if __name__ == "__main__":
    unittest.main()
