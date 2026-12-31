"""Servidor sempre ligado: conferência, guarda e diário (ADR-0024)."""

from __future__ import annotations

import logging
import os
import unittest
from argparse import Namespace
from unittest import mock

from ryx.core.outcome import UserError
from ryx.host import always, boot, guard, services
from ryx.host.services import FAILING, RUNNING, STOPPED, ServiceInfo
from ryx.modules import server
from ryx.work import journal
from ryx.work.scheduler import Facts
from tests.helpers import IS_WINDOWS, make_ctx, write
from tests.unit.host.test_services import RunitCase

NOW = 1_800_000_000


def info(name, state=RUNNING, pid=10, seconds=500):
    return ServiceInfo(name, state, True, pid, seconds, True, "")


class JournalTest(RunitCase):
    def setUp(self):
        super().setUp()
        self.paths = make_ctx(self.root)[0].paths

    def test_linha_estragada_nao_perde_as_outras(self):
        journal.note(self.paths, "a", "info", "um", at=NOW)
        with journal.events_path(self.paths).open("ab") as handle:
            handle.write(b'{"at": 5, "kind": "corta')  # queda de energia no meio
        journal.note(self.paths, "a", "info", "dois", at=NOW + 1)
        self.assertEqual([e["text"] for e in journal.events(self.paths)], ["dois", "um"])

    def test_tem_teto_e_nao_guarda_segredo(self):
        secret = "sk-" + "a1B2" * 8
        with mock.patch.object(journal, "MAX_EVENTS", 20):
            for n in range(200):
                journal.note(self.paths, "a", "info", f"{n} {secret}", at=NOW + n)
            found = journal.events(self.paths)
        raw = journal.events_path(self.paths).read_text("utf-8")
        self.assertNotIn(secret, raw)
        self.assertLessEqual(len(raw.splitlines()), 40)
        self.assertTrue(found[0]["text"].startswith("199 "))

    def test_disco_que_recusa_nao_derruba_quem_chamou(self):
        with mock.patch.object(journal, "_append", side_effect=OSError(28, "cheio")):
            journal.note(self.paths, "a", "info", "x")
            journal.sample(self.paths, {})

    def test_tempo_no_ar_sai_dos_buracos(self):
        for n in [*range(0, 10), *range(20, 30)]:  # 50 minutos sem medida
            journal.sample(self.paths, {"battery": 50}, NOW + n * journal.SAMPLE_S)
        end = NOW + 29 * journal.SAMPLE_S
        rows = journal.samples(self.paths, 24, end)
        found = journal.uptime(rows, end)
        self.assertEqual(len(rows), 20)
        self.assertEqual([gap["seconds"] for gap in found["gaps"]], [11 * journal.SAMPLE_S])
        self.assertAlmostEqual(found["percent"], 100 * 19 / 29, delta=0.1)
        self.assertIsNone(journal.uptime([], NOW))

    def test_medida_estranha_sai_como_desconhecida(self):
        write(
            journal.samples_path(self.paths),
            f'{{"at":{NOW},"battery":"x","load":NaN,"disk_free":5}}\n[]\n7\n',
        )
        rows = journal.samples(self.paths, 1, NOW)
        self.assertEqual(
            (rows[0]["battery"], rows[0]["load"], rows[0]["disk_free"]), (None, None, 5)
        )


class GuardTest(RunitCase):
    def setUp(self):
        super().setUp()
        self.paths = make_ctx(self.root)[0].paths
        self.now, self.items, self.told, self.revived = NOW, [], [], []
        self.problem, self.boot, self.facts = None, "a", Facts()

    def make(self):
        eyes = guard.Eyes(
            services=lambda: list(self.items),
            revive=self.revived.append,
            probe=lambda _n: self.problem,
            measure=lambda: (self.facts, None),
            tell=lambda text: self.told.append(text) or True,
            boot=lambda: self.boot,
        )
        return guard.Guard(self.paths, eyes, logging.getLogger("ryx-test"), lambda: self.now)

    def walk(self, watcher, seconds):
        for _ in range(int(seconds // guard.LOOK_S)):
            self.now += guard.LOOK_S
            watcher.look()

    def test_conta_o_reinicio_do_aparelho(self):
        self.make().welcome()
        self.assertEqual(self.told, [])
        self.now, self.boot = NOW + 7200, "b"
        self.make().welcome()
        self.assertIn("reiniciou", self.told[0])
        self.assertIn("2 horas", self.told[0])

    def test_programa_morto_pelo_sistema_e_contado_sem_falar_em_reinicio(self):
        self.make().welcome()
        self.now += 3000
        self.make().welcome()
        self.assertIn("50 minutos parado", self.told[0])
        self.now += 60  # religado logo: nada a dizer
        self.make().welcome()
        self.assertEqual(len(self.told), 1)

    def test_queda_e_volta_avisam_uma_vez(self):
        watcher = self.make()
        self.items = [info("site")]
        watcher.look()
        self.items = [info("site", pid=11, seconds=1)]
        self.walk(watcher, 60)
        self.assertEqual(self.told, ["site caiu; o supervisor religa."])
        self.items = [info("site", pid=11, seconds=90)]
        self.walk(watcher, 60)
        self.assertEqual(self.told[1:], ["site voltou e está de pé."])

    def test_memoria_baixa_diz_quem_mais_usa(self):
        self.facts = Facts(mem_available_mb=100, mem_total_mb=4000)
        for heavy, end in ((lambda: "ollama, com 2100 MB", " Quem mais usa: ollama, com 2100 MB."),
                           (lambda: None, "")):  # fmt: skip
            self.told.clear()
            watcher = self.make()
            watcher.eyes.heavy = heavy
            watcher.look()
            self.assertEqual(self.told, [guard.LEVELS["memoria"] + end])

    def test_queda_em_laco_vira_aviso_grave(self):
        watcher = self.make()
        for pid in range(10, 16):
            self.items = [info("site", pid=pid, seconds=2)]
            self.walk(watcher, 30)
        self.assertEqual(len(self.told), 2)
        self.assertIn("sem parar", self.told[1])

    def test_o_que_a_pessoa_parou_fica_parado(self):
        watcher = self.make()
        self.items = [info("site")]
        watcher.look()
        self.items, self.problem = [info("site", STOPPED, None, 5)], "porta 80"
        self.walk(watcher, 900)
        self.assertEqual((self.revived, self.told), ([], []))
        self.assertEqual(journal.events(self.paths)[0]["kind"], "parou")

    def test_religa_quem_nao_responde_mas_desiste(self):
        watcher, self.items = self.make(), [info("site")]
        self.problem = "porta 80"
        self.walk(watcher, guard.PROBE_S * 2 - 30)
        self.assertEqual(self.revived, [])
        self.walk(watcher, 3000)
        self.assertEqual(self.revived, ["site"] * guard.MAX_REVIVES)
        self.assertIn("não resolveu", self.told[-1])

    def test_recem_aberto_ainda_pode_estar_carregando(self):
        watcher, self.items = self.make(), [info("site", seconds=5)]
        self.problem = "porta 80"
        self.walk(watcher, 1800)
        self.assertEqual(self.revived, [])

    def test_medida_ruim_avisa_e_espera_para_repetir(self):
        self.facts = Facts(battery_percent=10, charging=False)
        watcher = self.make()
        self.walk(watcher, guard.REPEAT_S - 60)
        self.assertEqual(self.told, [guard.LEVELS["bateria"]])
        self.walk(watcher, 900)
        self.assertEqual(len(self.told), 2)

    def test_sem_medida_sem_aviso(self):
        self.walk(self.make(), 3600)
        self.assertEqual(self.told, [])

    def test_teto_por_hora_nao_perde_o_diario(self):
        watcher = self.make()
        self.items = [info(f"s{n}", FAILING, None, 1) for n in range(40)]
        watcher.look()
        self.assertEqual(len(self.told), guard.MAX_ALERTS)
        self.assertEqual(len(journal.events(self.paths, 100)), 40)

    def test_olho_quebrado_nao_fecha_os_outros(self):
        watcher = self.make()
        self.facts = Facts(battery_percent=10, charging=False)
        for error in (UserError("x"), OSError(5, "x"), ValueError("x")):
            watcher.eyes.services = mock.Mock(side_effect=error)
            watcher.look()
        watcher.eyes.tell = mock.Mock(side_effect=RuntimeError("sem rede"))
        self.now += guard.REPEAT_S + 1
        watcher.look()
        self.assertEqual(self.told, [guard.LEVELS["bateria"]])
        self.assertEqual(len(journal.events(self.paths)), 2)

    def test_memoria_estragada_nao_impede_de_comecar(self):
        for text in ("", "[]", '{"last": "x"}', "{" * 5000):
            write(guard.memory_path(self.paths), text)
            self.make().welcome()
        self.assertEqual(self.told, [])


class BootTest(RunitCase):
    def test_reconhece_script_da_pessoa_e_ignora_comentario(self):
        folder = self.home / ".termux" / "boot"
        self.assertIsNone(boot.starter(self.home))
        write(folder / "a.sh", "#!/bin/sh\n# runsvdir\ntermux-wake-lock\n. /etc/profile.d/x.sh\n")
        self.assertIsNone(boot.starter(self.home))
        for text in (
            "runsvdir $SVDIR &",
            ". $PREFIX/etc/profile",
            "exec service-daemon start",
            "source $PREFIX/etc/profile.d/start-services.sh",
        ):
            with self.subTest(text):
                write(folder / "b.sh", f"#!/bin/sh\n{text}\n")
                self.assertEqual(boot.starter(self.home), folder / "b.sh")

    def test_termux_boot_so_vale_com_prova(self):
        both = "package:com.termux\npackage:com.termux.boot"
        cases = [((0, both), True), ((0, "package:com.termux"), False), ((0, ""), None),
                 ((1, both), None), (None, None)]  # fmt: skip
        for answer, expected in cases:
            with self.subTest(answer):
                self.assertIs(always.boot_app(lambda _c, answer=answer: answer), expected)


@unittest.skipIf(IS_WINDOWS, "runit só existe no Termux")
class AlwaysTest(RunitCase):
    def setUp(self):
        super().setUp()
        self.ctx, self.lines = make_ctx(self.root, termux=True)
        self.home = self.ctx.paths.home
        for target, value in ((server, "runit"),):
            patch = mock.patch.object(target, value, lambda *_a: self.unit)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(always, "boot_app", lambda: True)
        patch.start()
        self.addCleanup(patch.stop)

    def always(self, apply=False, yes=False):
        self.lines.clear()
        with mock.patch.object(always, "run_status", lambda _c: (0, "")):
            server.run(Namespace(action="always", apply=apply, yes=yes), self.ctx)
        return "\n".join(self.lines)

    def test_sem_permissao_so_confere(self):
        for apply in (False, True):
            self.always(apply)
            self.assertEqual(self.unit.names(), [])
            self.assertIsNone(boot.starter(self.home))

    def test_liga_tudo_e_repetir_nao_muda(self):
        for _again in range(2):
            out = self.always(True, True)
        self.assertEqual(self.unit.names(), ["guarda", "painel"])
        self.assertTrue(all(i.enabled and i.state == RUNNING for i in self.unit.list()))
        self.assertEqual(boot.inspect(self.home, boot.SERVER), boot.MANAGED)
        self.assertIn("Termux:Boot instalado", out)

    def test_script_da_pessoa_fica_como_esta(self):
        path = write(self.home / ".termux" / "boot" / "meu.sh", "runsvdir x\n")
        self.always(True, True)
        self.assertEqual([p.name for p in path.parent.iterdir()], ["meu.sh"])

    def test_um_que_nao_sobe_nao_impede_os_outros(self):
        self.sv.crash.add("guarda")
        out = self.always(True, True)
        self.assertIn("não ficou de pé", out)
        self.assertEqual(self.unit.info("painel").state, RUNNING)

    def test_quem_nao_volta_e_dito(self):
        self.add("site")
        self.unit.act("site", "start")
        self.assertIn("ryx server enable site", self.always())

    def test_sondagem_so_no_que_e_do_ryx(self):
        from ryx.network import panel_app

        with mock.patch.object(panel_app, "load", lambda _p: (8799, "s")):
            with mock.patch.object(server, "port_open", lambda _p: False):
                self.assertIsNone(always.probe(self.ctx, "painel", self.unit))
                self.add("painel")
                self.assertEqual(always.probe(self.ctx, "painel", self.unit), "porta 8799")
                self.add("meu")
                self.assertIsNone(always.probe(self.ctx, "meu", self.unit))


@unittest.skipIf(IS_WINDOWS, "FIFO só existe no Termux")
class PeekTest(RunitCase):
    def build(self, phase=1, pid=77, age=30, size=20):
        folder = self.root / "s"
        (folder / "supervise").mkdir(parents=True, exist_ok=True)
        raw = (services.TAI64_UNIX + NOW - age).to_bytes(8, "big") + bytes(4)
        raw += pid.to_bytes(4, "little") + b"\0u\0" + bytes([phase])
        (folder / "supervise" / "status").write_bytes(raw[:size])
        ok = folder / "supervise" / "ok"
        if not ok.exists():
            os.mkfifo(ok)
        return folder

    def test_le_como_o_sv_e_so_com_o_runsv_vivo(self):
        folder = self.build()
        look = lambda: services.peek(folder, lambda: NOW)  # noqa: E731
        self.assertIsNone(look())  # ninguém lê o FIFO: arquivo velho
        reader = os.open(folder / "supervise" / "ok", os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, reader)
        self.assertEqual(look(), (RUNNING, 77, 30))
        self.build(phase=0, pid=0)
        self.assertEqual(look(), (STOPPED, None, 30))
        self.build(phase=2, pid=0)
        self.assertEqual(look()[0], FAILING)
        for bad in ({"phase": 9}, {"size": 19}):
            self.build(**bad)
            self.assertIsNone(look())
