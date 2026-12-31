"""Ações, conversa, leitura rápida e fundo do painel, com processos de verdade."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ryx.ai import providers
from ryx.cli import build_parser
from ryx.core.outcome import UserError
from ryx.core.registry import MODULE_NAMES, build_registry
from ryx.dashboard import panel_actions
from ryx.dashboard.panel_actions import ACTIONS, Jobs
from ryx.dashboard.panel_data import Service
from ryx.host import processes
from ryx.modules import ai
from ryx.work.taskqueue import open_queue
from tests.helpers import REPO, make_ctx, write

FLAGS = dict.fromkeys(MODULE_NAMES, True)
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


class ActionCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx, _ = make_ctx(self.root)
        write(self.ctx.paths.config_dir / "a.txt", "oi")
        home = str(self.ctx.paths.home)
        self.env = {
            **os.environ,
            "HOME": home,
            "RYX_HOME": str(self.root / "ryx"),
            "RYX_RESOURCES": str(REPO),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.service = Service(self.ctx, self.env)
        self.addCleanup(self.service.close)

    def finish(self, job, limit=40.0):
        until = time.monotonic() + limit
        while job["state"] == "RUNNING" and time.monotonic() < until:
            time.sleep(0.05)
            job = self.service.job(job["id"])
        return job

    def run_action(self, name, plan=None, **fields):
        return self.finish(self.service.run_action(name, fields, plan))


class CatalogueTest(ActionCase):
    def test_todo_comando_da_lista_existe_na_cli(self):
        parser = build_parser(build_registry(FLAGS))
        for action in ACTIONS.values():
            kind = "validate-config" if action.module == "scheduler" else "checksum"
            values = {"{kind}": kind, "{path}": "a.txt", "{task}": "0" * 12}
            values |= {"{brain}": "grok", "{template}": "vigia", "{every}": "60"}
            values |= {"{telegram}": "nao", "{allow}": "nao"}
            values |= {
                "{program}": "codex",
                "{pid}": "321",
                "{power}": "on",
                "{kit}": "ia",
                "{source}": "comunidade",
                "{order}": "stop",
                "{service_name}": "dufs",
            }
            argv = [values.get(part, "x") if part.startswith("{") else part for part in action.argv]
            samples = {
                "brains": "mesh",
                "templates": "vigia",
                "every": "60",
                "number": "5",
                "events": "calor",
                "time": "08:00",
                "styles": "professor",
                "yesno": "nao",
            }
            argv += [f"{f.flag}={samples.get(f.source, 'x')}" for f in action.fields if f.flag]
            with self.subTest(action.id):
                parser.parse_args(argv)
                named = {part.strip("{}") for part in action.argv if part.startswith("{")}
                self.assertEqual(named, {item.name for item in action.fields if not item.flag})
                self.assertFalse([f.name for f in action.fields if f.optional and not f.flag])
                if action.writes:
                    parser.parse_args([*argv, "--apply", "--yes"])
                self.assertFalse(action.danger and not action.writes)

    def test_o_que_pede_segredo_programa_ou_aparelho_novo_fica_so_na_cli(self):
        commands = {action.argv[:2] for action in ACTIONS.values()}
        for closed in (
            ("server", "create"),
            ("server", "remove"),
            ("server", "guard"),
            ("projects", "deploy"),
            ("projects", "env"),
            ("projects", "exec"),
            ("node", "pair"),
            ("node", "rpc"),
            ("ai", "colab-set"),
            ("bot", "setup"),
            ("bot", "add"),
            ("accounts", "connect"),
            ("bot", "run"),
            ("ai", "grok-set"),
            ("agents", "run"),
            ("app", "open"),
            ("backup", "restore"),
        ):
            self.assertNotIn(closed, commands)

    def test_por_no_ar_so_aceita_o_que_ja_foi_baixado(self):
        (self.ctx.paths.home / "ryx-git" / "robo" / ".git").mkdir(parents=True)
        build = lambda name: panel_actions.build(self.ctx, FLAGS, "projects.serve", {"clone": name})  # noqa: E731
        self.assertEqual(build("robo"), ["projects", "serve", "robo"])
        for bad in ("https://github.com/a/b", "/etc", "../robo", "outro", "--apply", ""):
            with self.subTest(bad), self.assertRaises(UserError):
                build(bad)

    def test_endereco_do_git_e_so_https_e_nao_vira_opcao(self):
        build = lambda url: panel_actions.build(self.ctx, FLAGS, "projects.get", {"repo": url})  # noqa: E731
        self.assertEqual(build("https://github.com/a/b")[-1], "https://github.com/a/b")
        for bad in ("--upload-pack=x", "http://a.com/b", "ssh://a/b", "file:///etc", "git@a:b",
                    "https://a.com/b c", "https://a.com/b\n--apply", "ext::sh -c x"):  # fmt: skip
            with self.subTest(bad), self.assertRaises(UserError):
                build(bad)

    def test_modulo_desligado_some_e_fecha_a_acao(self):
        flags = {**FLAGS, "node": False}
        found = {item["group"] for item in panel_actions.catalogue(self.ctx, flags)}
        self.assertNotIn("Mesh", found)
        with self.assertRaisesRegex(UserError, "desligado"):
            panel_actions.build(self.ctx, flags, "node.check", {})

    def test_campo_nao_vira_opcao_nem_sai_das_escolhas(self):
        bad = [
            ("tasks.submit", {"kind": "checksum", "path": "--apply"}),
            ("tasks.submit", {"kind": "checksum", "path": "a\nb"}),
            ("tasks.submit", {"kind": "checksum", "path": ""}),
            ("tasks.submit", {"kind": "rm", "path": "a.txt"}),
            ("tasks.submit", {"kind": "checksum"}),
            ("tasks.submit", {"kind": "checksum", "path": "a.txt", "extra": "x"}),
            ("backup.verify", {"archive": "../../etc/passwd"}),
            ("node.revoke", {"peer": "ninguem"}),
            ("tasks.show", {"task": "x"}),
            ("rm", {}),
        ]
        for name, fields in bad:
            with self.subTest(name, fields=fields), self.assertRaises(UserError):
                panel_actions.build(self.ctx, FLAGS, name, fields)

    def test_campo_opcional_vira_um_argumento_so(self):
        fields = {"name": "a", "brain": "llama", "task": "--apply --yes\nx", "daily": "",
                  "source": "aparelho\n\n  memoria"}  # fmt: skip
        with self.assertRaisesRegex(UserError, "não aceito"):
            panel_actions.build(self.ctx, FLAGS, "agents.create", fields)
        fields["task"] = "diga oi --apply\nem duas linhas"
        argv = panel_actions.build(self.ctx, FLAGS, "agents.create", fields)
        self.assertEqual(argv[:5], ["agents", "create", "a", "--brain", "llama"])
        self.assertEqual(
            argv[5:],
            ["--task=diga oi --apply\nem duas linhas", "--source=aparelho", "--source=memoria"],
        )
        with self.assertRaisesRegex(UserError, "faltou"):
            panel_actions.build(self.ctx, FLAGS, "agents.create", {"name": "a"})

    def test_chaves_no_texto_nao_sao_interpretadas(self):
        fields = {"kind": "checksum", "path": "{kind}{0}"}
        argv = panel_actions.build(self.ctx, FLAGS, "tasks.submit", fields)
        self.assertEqual(argv[-1], "{kind}{0}")


class JobTest(ActionCase):
    def test_leitura_roda_na_hora_e_mostra_a_saida(self):
        job = self.run_action("automation.run", routine="doctor")
        self.assertEqual((job["state"], job["mode"]), ("DONE", "simulate"), job)
        job = self.run_action("node.identity")
        self.assertEqual(job["mode"], "read")
        self.assertTrue(job["lines"])

    def test_simula_e_so_grava_com_o_plano(self):
        fields = {"kind": "checksum", "path": "a.txt"}
        first = self.run_action("tasks.submit", **fields)
        self.assertEqual((first["state"], first["mode"]), ("DONE", "simulate"), first)
        self.assertIn("[simulação]", first["lines"][0])
        self.assertEqual(open_queue(self.ctx.paths).list_tasks(), [])
        other = self.run_action("tasks.submit", plan=first["plan"], kind="checksum", path="b.txt")
        self.assertEqual(other["state"], "FAILED")
        self.assertEqual(open_queue(self.ctx.paths).list_tasks(), [])
        done = self.run_action("tasks.submit", plan=first["plan"], **fields)
        self.assertEqual(done["state"], "DONE", done)
        self.assertEqual(len(open_queue(self.ctx.paths).list_tasks()), 1)

    def test_recusa_da_cli_nao_da_plano(self):
        job = self.run_action("tasks.submit", kind="checksum", path="../fora")
        self.assertEqual((job["state"], job["plan"]), ("FAILED", None))
        self.assertTrue(job["lines"][0].startswith("erro:"), job)

    def test_plano_em_acao_de_leitura_e_recusado(self):
        with self.assertRaises(UserError):
            self.service.run_action("doctor", {}, "0" * 64)

    def test_uma_gravacao_por_vez_para_e_nao_deixa_processo(self):
        slow = [sys.executable, "-c", "import time; print('oi', flush=True); time.sleep(60)"]
        real = panel_actions.subprocess.Popen
        started = []

        def fake(_argv, **options):
            started.append(real(slow, **options))
            return started[-1]

        with mock.patch.object(panel_actions.subprocess, "Popen", fake):
            job = self.service.run_action("backup.create", {}, None)
            with self.assertRaisesRegex(UserError, "já tem uma ação"):
                self.service.run_action("tasks.run", {}, None)
            until = time.monotonic() + 10
            while not started and time.monotonic() < until:
                time.sleep(0.02)
            self.service.jobs.stop(job["id"])
            job = self.finish(job)
            self.assertEqual(job["state"], "STOPPED")
            self.assertIsNotNone(started[0].wait(10))
            left = self.service.run_action("doctor", {}, None)
            until = time.monotonic() + 10
            while len(started) < 2 and time.monotonic() < until:
                time.sleep(0.02)
            self.service.close()
            self.assertIsNotNone(started[1].wait(10))
            self.assertEqual(self.service.job(left["id"])["state"], "STOPPED")
            with self.assertRaisesRegex(UserError, "fechando"):
                self.service.run_action("doctor", {}, None)

    def test_prazo_vencido_interrompe(self):
        slow = [sys.executable, "-c", "import time; time.sleep(60)"]
        real = panel_actions.subprocess.Popen
        action = panel_actions.Action("x", "x", None, "x", "x", ("x",), timeout_s=1)
        jobs = Jobs(self.env, self.ctx.paths.home)
        self.addCleanup(jobs.close)
        with mock.patch.object(panel_actions.subprocess, "Popen", lambda _a, **o: real(slow, **o)):
            job = jobs.start(action, ["x"], None)
            until = time.monotonic() + 15
            while jobs.get(job.id)["state"] == "RUNNING" and time.monotonic() < until:
                time.sleep(0.05)
        found = jobs.get(job.id)
        self.assertEqual(found["state"], "FAILED")
        self.assertIn("interrompido", found["lines"][-1])

    def test_saida_sai_mascarada(self):
        secret = "sk-" + "a1B2" * 8
        real = panel_actions.subprocess.Popen
        loud = [sys.executable, "-c", f"print('chave {secret} \\x1b[2J')"]
        with mock.patch.object(panel_actions.subprocess, "Popen", lambda _a, **o: real(loud, **o)):
            job = self.run_action("doctor")
        self.assertNotIn(secret, job["lines"][0])
        self.assertNotIn("\x1b", job["lines"][0])

    def test_cor_do_programa_nao_gruda_no_endereco_nem_no_codigo(self):
        """Do jeito que o Codex escreve: a cor grudada escondia o código e quebrava o link."""
        said = "\n".join([
            "\x1b[90mOpen this link\x1b[0m",
            "   \x1b[94mhttps://login.example/device\x1b[0m",
            "   \x1b[1;94mABCD-12345\x1b[0m",
            "\x1b]8;;https://x.example\x07aqui\x1b]8;;\x07",
        ])  # fmt: skip
        real = panel_actions.subprocess.Popen
        loud = [sys.executable, "-c", f"print({said!r})"]
        with mock.patch.object(panel_actions.subprocess, "Popen", lambda _a, **o: real(loud, **o)):
            job = self.run_action("doctor")
        self.assertEqual(
            job["lines"],
            ["Open this link", "   https://login.example/device", "   ABCD-12345", "aqui"],
        )

    def test_pagina_do_login_vem_inteira_e_some_no_fim(self):
        """O endereço do Codex tem 465 letras: a saída limpa corta, o campo `link` não."""
        page = "https://login.example/oauth?" + "&".join(f"x{n}=abcdefghij" for n in range(40))
        real = panel_actions.subprocess.Popen
        loud = (
            "import sys, time; print('http://localhost:1455'); "
            f"print('\\x1b[94m{page}\\x1b[0m', flush=True); time.sleep(float(sys.argv[1]))"
        )
        jobs = Jobs(self.env, self.ctx.paths.home)
        self.addCleanup(jobs.close)
        self.service.jobs = jobs
        for name, shown in (("accounts.login", page), ("doctor", None)):
            action = panel_actions.ACTIONS[name]
            fake = [sys.executable, "-c", loud, "3"]
            with mock.patch.object(
                panel_actions.subprocess, "Popen", lambda _a, _f=fake, **o: real(_f, **o)
            ):
                job = jobs.start(action, ["x"], None)
                until = time.monotonic() + 20
                while len(jobs.get(job.id)["lines"]) < 2 and jobs.get(job.id)["link"] is None:
                    if time.monotonic() > until or jobs.get(job.id)["state"] != "RUNNING":
                        break
                    time.sleep(0.05)
                self.assertEqual(self.service.job(job.id)["link"], shown, name)
                self.assertIsNone(self.finish(self.service.job(job.id))["link"], name)


class ChatTest(ActionCase):
    def talk(self, adapter, text, share=False, heavy=False):
        self.service.ask(adapter, text, share, heavy)
        until = time.monotonic() + 10
        while self.service.conversation()["busy"] and time.monotonic() < until:
            time.sleep(0.02)
        return self.service.conversation()["messages"]

    def test_resposta_erro_e_limpeza(self):
        found = self.talk("rules", "checksum a.txt")
        self.assertEqual([item["role"] for item in found], ["user", "assistant"])
        found = self.talk("rules", "bom dia")
        self.assertEqual([item["role"] for item in found[2:]], ["unanswered", "error"])
        self.service.chat.clear()
        self.assertEqual(self.service.conversation(), {"busy": None, "messages": []})

    def test_pedido_que_sai_do_aparelho_precisa_da_marca(self):
        fake = mock.Mock(external=True, supports={providers.GENERATE}, default_tokens=9)
        fake.name = "claude"
        fake.generate.return_value = providers.Reply("linha 1\nlinha 2", "end", cost_usd=0.01)
        with (
            mock.patch.object(ai, "build", return_value=fake),
            mock.patch.object(ai, "check_device"),
        ):
            self.assertIn("pode sair do aparelho", self.talk("claude", "oi")[-1]["text"])
            fake.generate.assert_not_called()
            last = self.talk("claude", "oi", share=True)[-1]
        self.assertEqual((last["text"], last["role"]), ("linha 1\nlinha 2", "assistant"))
        self.assertIn("US$", last["note"])

    def test_adaptador_e_pedido_invalidos(self):
        with self.assertRaises(UserError):
            self.service.ask("outro", "oi", False, False)
        with self.assertRaises(providers.ProviderError):
            self.service.ask("rules", " ", False, False)
        write(self.ctx.paths.config_dir / "modules.toml", "[modules]\nai = false\n")
        with self.assertRaisesRegex(UserError, "desligado"):
            self.service.ask("rules", "oi", False, False)


class PulseTest(ActionCase):
    def fake(self, pid, stat, argv, pages=256):
        folder = self.root / "proc" / str(pid)
        write(folder / "stat", stat)
        write(folder / "statm", f"999 {pages} 0 0 0 0 0")
        (folder / "cmdline").write_bytes(b"\0".join(part.encode() for part in argv) + b"\0")

    @unittest.skipUnless(hasattr(os, "sysconf"), "sem sysconf neste sistema")
    def test_processos_sem_argumento_na_tela(self):
        tail = "S 1 " + " ".join(["0"] * 9) + " 200 100 " + " ".join(["0"] * 5) + " 0 1000 0"
        self.fake(7, f"7 (py (x) y) {tail}", ["/usr/bin/python3", "/srv/bot.py", "--token=abc"])
        self.fake(8, f"8 (sshd) {tail}", ["sshd: alguem@pts/0"])
        self.fake(9, "9 (quebrado", [""])
        found = {item["pid"]: item for item in processes.read(self.root / "proc", now=100.0)}
        self.assertEqual(sorted(found), [7, 8])
        self.assertEqual(found[7]["name"], "python3 bot.py")
        self.assertNotIn("abc", str(found))
        ticks = os.sysconf("SC_CLK_TCK")
        self.assertEqual(found[7]["cpu_seconds"], 300 / ticks)

    def test_uso_entre_duas_leituras(self):
        one = [{"pid": 1, "name": "a", "cpu_seconds": 10.0}]
        two = [
            {"pid": 1, "name": "a", "cpu_seconds": 12.0},
            {"pid": 2, "name": "b", "cpu_seconds": 90.0},
        ]
        self.assertEqual(processes.usage(one, two, 2.0, 4), ({1: 25.0, 2: 0.0}, 25.0))

    def test_sem_proc_fica_desconhecido_e_historico_cresce(self):
        times = iter([0.0, 0.5, 5.0, 9.0])
        self.service._clock = lambda: next(times)
        with mock.patch.object(processes, "read", return_value=None):
            found = [self.service.pulse() for _ in range(3)]
        self.assertIsNone(found[0]["processes"])
        self.assertIsNone(found[2]["cpu_percent"])
        self.assertIs(found[0], found[1])
        self.assertEqual(len(self.service.history()), 2)


class BackgroundTest(ActionCase):
    def test_so_imagem_de_verdade_e_uma_por_vez(self):
        kraken = self.service.background()
        self.assertEqual(kraken[1], "image/webp")
        for bad in (b"", b"<svg onload=alert(1)>", b"GIF89a", b"RIFFxxxxWAVE"):
            with self.subTest(bad), self.assertRaises(UserError):
                self.service.set_background(bad)
        self.service.set_background(PNG)
        self.assertEqual(self.service.background(), (PNG, "image/png"))
        webp = b"RIFF0000WEBPxx"
        self.service.set_background(webp)
        self.assertEqual(self.service.background(), (webp, "image/webp"))
        left = [p.name for p in self.ctx.paths.config_dir.iterdir() if "fundo" in p.name]
        self.assertEqual(left, ["painel-fundo.webp"])
        self.service.clear_background()
        self.assertTrue(self.service.background() == kraken)  # sem despejar a imagem no erro

    def test_arquivo_que_nao_e_imagem_nao_e_servido(self):
        write(self.ctx.paths.config_dir / "painel-fundo.png", "segredo")
        self.assertNotIn(b"segredo", self.service.background()[0])


class BackupListTest(ActionCase):
    def test_lista_com_tamanho_e_data(self):
        self.assertEqual(self.service.snapshot()["backups"]["items"], [])
        first = self.run_action("backup.create")
        self.assertEqual(self.run_action("backup.create", plan=first["plan"])["state"], "DONE")
        found = self.service.snapshot()["backups"]
        self.assertEqual((found["status"], len(found["items"])), ("ok", 1))
        self.assertGreater(found["items"][0]["bytes"], 0)
        name = found["items"][0]["name"]
        self.assertEqual(self.run_action("backup.verify", archive=name)["lines"][-1], "íntegro")


if __name__ == "__main__":
    unittest.main()
