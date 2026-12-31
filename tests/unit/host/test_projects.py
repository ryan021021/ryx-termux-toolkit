"""Projetos no ar (ADR-0026). Com programas de verdade; o supervisor é trocado por um simples."""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ryx.core.outcome import UserError
from ryx.host import projects
from ryx.modules.projects import answers
from tests.helpers import IS_WINDOWS, make_ctx, write


class ProjectsCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ctx, self.lines = make_ctx(self.root)
        self.paths = self.ctx.paths
        self.source = self.root / "meu"
        self.source.mkdir()
        self.ran, self.process, self.starts = [], None, 0
        self.addCleanup(self.stop)
        self.hands = projects.Hands(self.restart, answers, self.alive, self.lines.append, self.run_)

    def run_(self, command, folder, _timeout):
        self.ran.append(command)
        return 0, ""

    def stop(self):
        if self.process:
            self.process.kill()
            self.process.wait()

    def restart(self, name):
        self.stop()
        self.starts += 1
        command, folder, env = projects.prepare_exec(self.paths, name, os.environ)
        self.process = subprocess.Popen(
            command, cwd=folder, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )

    def alive(self, _name):
        return self.process.poll() is None

    def deploy(self, name="site", port=None, hands=None):
        return projects.publish(self.paths, name, str(self.source), port, hands or self.hands)

    def page(self, port):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", "/")
        return connection.getresponse().read().decode()


class PublishTest(ProjectsCase):
    def test_publica_atualiza_e_volta(self):
        write(self.source / "index.html", "um")
        port = self.deploy()["port"]
        self.assertEqual(self.page(port), "um")
        write(self.source / "index.html", "dois")
        self.assertEqual(self.deploy()["port"], port)
        self.assertEqual(self.page(port), "dois")
        projects.rollback(self.paths, "site", self.hands)
        answers(port, 10)
        self.assertEqual(self.page(port), "um")
        with self.assertRaisesRegex(UserError, "anterior guardada"):
            projects.rollback(self.paths, "site", self.hands)

    def test_registro_sem_um_campo_e_recusado_em_vez_de_quebrar_a_tela(self):
        write(self.source / "index.html", "um")
        self.deploy()
        path = projects.state_path(self.paths)
        good = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(projects.overview(self.paths)), 1)
        for key in ("from", "title", "web", "at", "command"):
            bad = json.loads(json.dumps(good))
            item = bad["projects"]["site"]
            (item if key in item else item["versions"][0]).pop(key)
            write(path, json.dumps(bad))
            with self.subTest(key), self.assertRaisesRegex(UserError, "formato inválido"):
                projects.overview(self.paths)

    def test_versao_quebrada_nao_derruba_a_que_funciona(self):
        write(self.source / "index.html", "bom")
        port = self.deploy()["port"]
        (self.source / "index.html").unlink()
        write(self.source / "main.py", "raise SystemExit(3)")
        with mock.patch.object(projects, "GUESS_S", 1):
            with self.assertRaisesRegex(UserError, "a versão anterior voltou"):
                self.deploy()
        self.assertEqual(self.page(port), "bom")
        item = projects.get(self.paths, "site")
        self.assertEqual(len(item["versions"]), 1)
        self.assertEqual([p.name for p in projects.root(self.paths, "site").iterdir()],
                         [item["current"]])  # fmt: skip

    def test_programa_sem_pagina_basta_ficar_de_pe(self):
        write(self.source / "main.py", "import time; time.sleep(60)")
        with mock.patch.object(projects, "GUESS_S", 1):
            self.deploy("robo")
        self.assertFalse(projects.overview(self.paths)[0]["web"])

    def test_instalacao_que_falha_nao_deixa_resto(self):
        write(self.source / "main.py", "")
        write(self.source / "requirements.txt", "x")
        self.hands.run = lambda *_a: (1, "linha\nnão compila\x1b[2J")
        with self.assertRaisesRegex(UserError, "não compila"):
            self.deploy()
        self.assertEqual(projects.load(self.paths), {})
        self.assertEqual(list(projects.root(self.paths, "site").iterdir()), [])

    def test_guarda_so_as_ultimas_versoes(self):
        write(self.source / "index.html", "x")
        for _ in range(projects.KEPT + 2):
            self.deploy()
        self.assertEqual(len(projects.get(self.paths, "site")["versions"]), projects.KEPT)
        self.assertEqual(len(list(projects.root(self.paths, "site").iterdir())), projects.KEPT)

    def test_porta_de_outro_projeto_e_recusada(self):
        write(self.source / "index.html", "x")
        port = self.deploy("um")["port"]
        with self.assertRaisesRegex(UserError, "outro projeto"):
            self.deploy("dois", port)
        self.assertNotIn("dois", projects.load(self.paths))

    def test_remover_nao_toca_na_origem(self):
        write(self.source / "index.html", "x")
        self.deploy()
        projects.set_variable(self.paths, "site", "CHAVE", "v")
        self.stop()
        projects.forget(self.paths, "site")
        self.assertTrue((self.source / "index.html").exists())
        self.assertFalse(projects.root(self.paths, "site").exists())
        self.assertFalse(projects.env_path(self.paths, "site").exists())


class DetectTest(ProjectsCase):
    def test_tipos(self):
        def look(**found):
            folder = Path(tempfile.mkdtemp(dir=self.root))
            for name, text in found.items():
                write(folder / name.replace("__", "/").replace("_", "."), text)
            return projects.detect(folder)

        self.assertEqual(look(index_html="x").web, True)
        self.assertEqual(look(dist__index_html="x").command[-2], "dist")
        self.assertIsNone(look(main_py="x").web)
        self.assertFalse(look(bot_py="x").web)
        node = look(package_json='{"scripts": {"start": "node x"}}')
        self.assertEqual((node.command, node.installs[0][1]), (["npm", "start"], "install"))
        self.assertEqual(look(Procfile="# x\nweb: python a.py $PORT\n").command[2],
                         "exec python a.py $PORT")  # fmt: skip
        self.assertFalse(look(Procfile="worker: x").web)
        self.assertEqual(len(look(main_py="x", requirements_txt="y").installs), 2)
        for found in ({}, {"package_json": "[]"}, {"package_json": "{"}, {"Procfile": "nada"}):
            with self.subTest(found), self.assertRaisesRegex(UserError, "não reconheci"):
                look(**found)

    def test_ambiente_do_python_usa_o_pip_do_sistema_quando_ele_existe(self):
        # No Termux o Python vem sem o pip embutido, e `venv` sem `--without-pip` falha.
        with (
            mock.patch.object(projects.importlib.util, "find_spec", return_value=object()),
            mock.patch.object(projects.sys, "prefix", projects.sys.base_prefix),
        ):
            command = projects.venv("v")
            self.assertIn("--without-pip", command)
            code, _ = projects.run_command(command, self.source, 60)
        self.assertEqual(code, 0)
        self.assertTrue((self.source / "v" / "pyvenv.cfg").is_file())
        with mock.patch.object(projects.importlib.util, "find_spec", return_value=None):
            self.assertNotIn("--without-pip", projects.venv("v"))

    def test_origem_estranha_e_recusada(self):
        bad_ones = (
            "http://a.b/c ssh://a/b git@github.com:a/b file:///etc ext::sh "
            "https://u:p@a.b/c https:///x https://a.b/c?x=1 /nao/existe"
        )
        for bad in bad_ones.split():
            with self.subTest(bad), self.assertRaises(UserError):
                projects.check_source(bad)
        self.assertEqual(projects.check_source("https://a.b/c")[0], "git")

    def test_git_so_aceita_https_e_endereco_nunca_vira_opcao(self):
        with mock.patch.object(projects.shutil, "which", lambda _c: "/bin/git"):
            projects.fetch(("git", "https://a.b/c"), self.root / "x", self.run_)
        command = self.ran[0]
        self.assertLess(command.index("--"), command.index("https://a.b/c"))
        self.assertIn("protocol.allow=never", command)

    def test_nao_copia_a_si_mesmo_nem_as_sobras(self):
        write(self.source / "node_modules" / "x", "x")
        write(self.source / "a", "x")
        projects.fetch(("pasta", str(self.source)), self.root / "copia")
        self.assertEqual([p.name for p in (self.root / "copia").iterdir()], ["a"])
        with self.assertRaises(UserError):
            projects.fetch(("pasta", str(self.root)), self.root / "z" / "copia")

    @unittest.skipIf(IS_WINDOWS, "atalho pede permissão no Windows")
    def test_atalho_nao_esconde_que_a_copia_cairia_dentro(self):
        (self.root / "atalho").symlink_to(self.root / "real")
        write(self.root / "real" / "a", "x")
        with self.assertRaises(UserError):
            projects.fetch(("pasta", str(self.root / "atalho")), self.root / "real" / "copia")


class EnvTest(ProjectsCase):
    def setUp(self):
        super().setUp()
        write(self.source / "index.html", "x")
        self.deploy()

    def test_variavel_chega_ao_programa_e_nao_ao_painel(self):
        projects.set_variable(self.paths, "site", "CHAVE", "segredo-x")
        inherited = {"PATH": "/x", "RYX_HOME": "/y", "PYTHONPATH": "/z", "PORT": "1"}
        env = projects.prepare_exec(self.paths, "site", inherited)[2]
        self.assertEqual((env["CHAVE"], env["PATH"]), ("segredo-x", "/x"))
        self.assertNotEqual(env["PORT"], "1")
        self.assertFalse({"RYX_HOME", "PYTHONPATH"} & set(env))
        self.assertNotIn("segredo-x", json.dumps(projects.overview(self.paths)))
        if not IS_WINDOWS:
            mode = projects.env_path(self.paths, "site").stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)
        projects.set_variable(self.paths, "site", "CHAVE", None)
        self.assertEqual(projects.variables(self.paths, "site"), {})

    def test_nome_de_variavel_do_sistema_e_recusado(self):
        for key in ("LD_PRELOAD", "PATH", "PORT", "a", "A B", "", "1A"):
            with self.subTest(key), self.assertRaises(UserError):
                projects.set_variable(self.paths, "site", key, "x")

    def test_arquivo_estragado_e_dito_sem_mostrar_o_conteudo(self):
        write(projects.env_path(self.paths, "site"), '{"a": "segredo-x"}')
        with self.assertRaises(UserError) as caught:
            projects.variables(self.paths, "site")
        self.assertNotIn("segredo-x", str(caught.exception))
        for text in ("", "[]", '{"version": 1, "projects": {"../x": {}}}',
                     '{"version": 1, "projects": {"a": {"source": "x"}}}'):  # fmt: skip
            write(projects.state_path(self.paths), text)
            with self.subTest(text), self.assertRaises(UserError):
                projects.load(self.paths)


@unittest.skipIf(IS_WINDOWS, "grupo de processos é do Termux")
class RunCommandTest(ProjectsCase):
    def test_estourou_o_tempo_leva_os_filhos_junto(self):
        mark = self.root / "vivo"
        script = f"(sleep 3; touch {mark}) & wait"
        begin = time.monotonic()
        self.assertEqual(projects.run_command(["sh", "-c", script], self.root, 1)[0], 124)
        self.assertLess(time.monotonic() - begin, 2.5)
        time.sleep(2.5)
        self.assertFalse(mark.exists())
