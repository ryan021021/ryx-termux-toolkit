"""Repositórios baixados do Git (ADR-0028). Com o git de verdade; só o endereço vira uma pasta."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ryx.core.outcome import UserError
from ryx.host import files, projects
from ryx.modules import projects as module
from ryx.shop import repos
from tests.helpers import IS_WINDOWS, make_ctx, write

URL = "https://github.com/alguem/meu-site"


def row(**change):
    return {
        "full_name": "alguem/meu-site", "description": "Um site", "stargazers_count": 7,
        "size": 2048, "language": "Python", "license": {"spdx_id": "MIT"},
        "pushed_at": "2026-12-01T10:00:00Z", "archived": False, "html_url": "https://mau.example",
        **change,
    }  # fmt: skip


@unittest.skipIf(shutil.which("git") is None, "sem git")
class ReposCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        self.ctx, self.lines = make_ctx(self.home)
        self.paths = self.ctx.paths
        self.far = self.home / "longe"
        self.far.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit("index.html", "um")

    def git(self, *args, folder=None):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            cwd=folder or self.far, check=True, capture_output=True,
        )  # fmt: skip

    def commit(self, name, text):
        write(self.far / name, text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")

    def run_(self, command, folder, timeout):
        """O mesmo comando, com a pasta no lugar do endereço, que não existe na internet."""
        local = [self.far.as_uri() if part == URL else part for part in command]
        local[1:1] = ["-c", f"url.{self.far.as_uri()}.insteadOf={URL}"]
        local = [p.replace("protocol.allow=never", "protocol.file.allow=always") for p in local]
        return projects.run_command(local, folder, timeout)

    def get(self):
        return repos.get(self.paths, URL, self.run_)


class DownloadTest(ReposCase):
    def test_baixa_atualiza_e_mostra(self):
        self.assertEqual(self.get(), "meu-site")
        folder = repos.root(self.paths) / "meu-site"
        self.assertEqual((folder / "index.html").read_text(encoding="utf-8"), "um")
        found = repos.overview(self.paths)[0]
        self.assertEqual((found["name"], found["kind"], found["project"]),
                         ("meu-site", "Site estático", None))  # fmt: skip
        self.assertFalse(repos.pull(self.paths, "meu-site", self.run_))
        self.commit("index.html", "dois")
        self.assertTrue(repos.pull(self.paths, "meu-site", self.run_))
        self.assertEqual((folder / "index.html").read_text(encoding="utf-8"), "dois")
        with self.assertRaisesRegex(UserError, "já está baixado"):
            self.get()

    def test_mudanca_sua_nao_e_apagada_pela_atualizacao(self):
        self.get()
        mine = repos.root(self.paths) / "meu-site" / "index.html"
        write(mine, "meu texto")
        self.commit("index.html", "dois")
        with self.assertRaisesRegex(UserError, "atualizar o repositório não deu certo"):
            repos.pull(self.paths, "meu-site", self.run_)
        self.assertEqual(mine.read_text(encoding="utf-8"), "meu texto")

    def test_download_que_falha_nao_deixa_nada(self):
        def cut(command, _folder, _timeout):
            write(Path(command[-1]) / "metade", "x")
            return 128, "fatal: caiu"

        with self.assertRaisesRegex(UserError, "caiu"):
            repos.get(self.paths, URL, cut)
        self.assertEqual(list(repos.root(self.paths).iterdir()), [])
        (repos.root(self.paths) / ".baixando-morto").mkdir()
        self.get()
        self.assertEqual([p.name for p in repos.root(self.paths).iterdir()], ["meu-site"])

    def test_sem_espaco_nem_comeca(self):
        full = shutil._ntuple_diskusage(10, 9, 1)
        with mock.patch.object(repos.shutil, "disk_usage", return_value=full):
            with self.assertRaisesRegex(UserError, "1 GB"):
                self.get()

    def test_gancho_da_pessoa_nao_roda(self):
        hooks = self.home / "ganchos"
        write(hooks / "post-checkout", f"#!/bin/sh\ntouch {(self.home / 'rodou').as_posix()}\n")
        (hooks / "post-checkout").chmod(0o755)
        config = self.home / "gitconfig"
        write(config, f"[core]\n\thooksPath = {hooks.as_posix()}\n")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}):
            subprocess.run(["git", "clone", "-q", str(self.far), str(self.home / "prova")],
                           check=True, capture_output=True)  # fmt: skip
            self.assertTrue((self.home / "rodou").exists(), "a prova precisa de um gancho que roda")
            (self.home / "rodou").unlink()
            self.get()
        self.assertFalse((self.home / "rodou").exists())

    def test_so_https_mesmo_que_o_endereco_mude_no_caminho(self):
        code, _out = projects.run_command(
            [*repos.GIT, "clone", "--", self.far.as_uri(), str(self.home / "x")], self.home, 30
        )
        self.assertNotEqual(code, 0)
        self.assertFalse((self.home / "x").exists())

    def test_apagar_vai_para_a_lixeira_e_volta(self):
        self.get()
        ident = repos.drop(self.paths, "meu-site")
        self.assertEqual(repos.overview(self.paths), [])
        files.restore(self.paths, repos.SHELF, ident)
        self.assertEqual(repos.names(self.paths), ["meu-site"])

    @unittest.skipIf(IS_WINDOWS, "precisa de link simbólico")
    def test_atalho_dentro_do_repositorio_nao_prende_a_tela(self):
        self.get()
        folder = repos.root(self.paths) / "meu-site"
        (folder / "index.html").unlink()
        for name in ("package.json", "Procfile"):
            (folder / name).symlink_to("/dev/zero")
        self.assertIsNone(repos.overview(self.paths)[0]["kind"])


class AddressTest(ReposCase):
    def test_endereco(self):
        for text in (URL, URL + ".git", URL + "/tree/main/src?tab=readme#topo", f"  {URL}/ ",
                     "https://www.github.com/alguem/meu-site"):  # fmt: skip
            with self.subTest(text):
                self.assertEqual(repos.tidy(text), URL)
        self.assertEqual(repos.tidy("https://codeberg.org/a/b.git"), "https://codeberg.org/a/b.git")
        self.assertEqual(repos.name_of("https://codeberg.org/a/b.git"), "b")

    def test_endereco_recusado(self):
        for bad in ("http://github.com/a/b", "git@github.com:a/b", "ssh://x/y", "file:///etc",
                    "/etc", "--upload-pack=x", "", "https://eu:senha@x.com/a", "ext::sh -c x",
                    "https://@x.com/a", "https://x.com/a b", "https://x\\y.com/a", "https://x$(y)/a",
                    "https://github.com/a", "https://x.com/a?b=1",
                    "https://x.com/a\nb"):  # fmt: skip
            with self.subTest(bad), self.assertRaises(UserError):
                repos.tidy(bad)
        for bad in ("https://x.com/", "https://x.com/..", "https://x.com/%2e%2e"):
            with self.subTest(bad), self.assertRaises(UserError):
                repos.name_of(bad)

    def test_nome_de_fora_nao_sai_da_pasta(self):
        for bad in ("..", ".", "../longe", "/etc", ".lixeira", "", "a/b", "nada"):
            with self.subTest(bad), self.assertRaises(UserError):
                repos.find(self.paths, bad)

    def test_senha_no_endereco_guardado_nao_aparece(self):
        self.get()
        config = repos.root(self.paths) / "meu-site" / ".git" / "config"
        write(config, '[remote "origin"]\n\turl = https://eu:segredo@x.com/a/b?t=segredo\n')
        found = repos.overview(self.paths)[0]
        self.assertEqual(found["source"], "https://x.com/a/b")

    def test_nome_no_ar(self):
        for name, want in (("Meu_Site.js", "meu-site-js"), ("3d", "p-3d"), ("a" * 60, "a" * 24)):
            self.assertEqual(repos.project_name(name), want)


class SearchTest(unittest.TestCase):
    def search(self, items, text="site  legal"):
        self.asked = []

        def read(url):
            self.asked.append(url)
            return json.dumps({"items": items})

        return repos.search(text, read)

    def test_le_a_resposta_e_nao_confia_no_link(self):
        odd = row(full_name="a/b", description="\x1b[2J" + "z" * 900, license=None, size=None)
        found = self.search([row(), row(full_name="../x"), odd])
        self.assertEqual([item["name"] for item in found], ["alguem/meu-site", "a/b"])
        self.assertEqual(found[0]["url"], URL)
        self.assertEqual((found[0]["mb"], found[0]["day"]), (2, "2026-12-01"))
        self.assertNotIn("\x1b", found[1]["about"])
        self.assertLess(len(found[1]["about"]), 260)
        self.assertEqual(self.asked[0], f"{repos.SEARCH}?q=site+legal&sort=stars&per_page=20")

    def test_resposta_estranha_vira_erro_claro(self):
        for body in (
            "",
            "[]",
            "{}",
            '{"items": 3}',
            '{"items": [3]}',
            '{"items": [{}]}',
            "[" * 9999,
        ):
            with self.subTest(body[:20]), self.assertRaisesRegex(UserError, "GitHub"):
                repos.search("site", lambda _url, body=body: body)

    def test_limite_do_github_diz_para_esperar(self):
        def refuse(_url):
            raise UserError("a página respondeu HTTP 403")

        with self.assertRaisesRegex(UserError, "espere"):
            repos.search("site", refuse)

    def test_texto_ruim_nao_sai_do_aparelho(self):
        for bad in ("", "a", "x" * 81, "a\x00b"):
            with self.subTest(bad[:5]), self.assertRaises(UserError):
                self.search([], bad)
            self.assertEqual(self.asked, [])


class CommandTest(ReposCase):
    def call(self, *argv):
        import argparse

        parser = argparse.ArgumentParser()
        module.add_parser(parser.add_subparsers())
        self.lines.clear()
        return module.run(parser.parse_args(["projects", *argv]), self.ctx)

    def test_simular_nao_baixa(self):
        self.call("get", URL)
        self.assertIn("[simulação]", self.lines[0])
        self.assertFalse(repos.root(self.paths).exists())

    def test_baixar_e_apagar_pelo_comando(self):
        real = repos.get
        with mock.patch.object(repos, "get", lambda paths, url: real(paths, url, self.run_)):
            self.call("get", URL, "--apply", "--yes")
        self.assertIn("ryx projects serve meu-site", self.lines[-1])
        self.call("downloads")
        self.assertIn("dá para pôr no ar", self.lines[0])
        self.call("drop", "meu-site")
        self.assertEqual(repos.names(self.paths), ["meu-site"])
        self.call("drop", "meu-site", "--apply")
        self.assertEqual(repos.names(self.paths), [])

    def test_por_no_ar_nao_toma_o_nome_de_outro_projeto(self):
        self.get()
        other = {"versions": [], "current": None, "source": "/outra", "from": "pasta", "port": 8901}
        projects._change(self.paths, lambda items: items.update({"meu-site": other}))
        with self.assertRaisesRegex(UserError, "já há outro projeto"):
            self.call("serve", "meu-site")


if __name__ == "__main__":
    unittest.main()
