import signal
import tempfile
import threading
import time
import unittest
from argparse import Namespace
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest import mock

from ryx.core.outcome import OK, Check, UserError
from ryx.core.permissions import Risk
from ryx.core.state import load_state
from ryx.host import boot
from ryx.host.backup import create_backup, list_backups
from ryx.modules import automation
from tests.helpers import make_ctx, write


def args(action="run", name=None, apply=False, yes=False):
    return Namespace(action=action, name=name, apply=apply, yes=yes)


class AutomationTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ctx, self.lines = make_ctx(self.root, overrides={"backup": {"keep": 1}})

    def tearDown(self):
        self._tmp.cleanup()

    def seed_backups(self, count):
        source = write(self.ctx.paths.config_dir / "config.toml", "[core]\n")
        for day in range(1, count + 1):
            create_backup(self.ctx.paths, [source], datetime(2026, 1, day))

    def test_rotinas_sao_fechadas_e_tem_risco_declarado(self):
        self.assertEqual(set(automation.ROUTINES), {"doctor", "backup-config", "prune-backups"})
        risks = {n: r.risk for n, r in automation.ROUTINES.items()}
        self.assertEqual(risks["doctor"], Risk.READ)
        self.assertEqual(risks["backup-config"], Risk.REVERSIBLE)
        self.assertEqual(risks["prune-backups"], Risk.SENSITIVE)

    def test_list_mostra_todas(self):
        automation.run(args("list"), self.ctx)
        self.assertEqual(len(self.lines), 3)
        self.assertTrue(any("prune-backups [" in line for line in self.lines))

    def test_rotina_desconhecida_e_erro(self):
        with self.assertRaisesRegex(UserError, "desconhecida"):
            automation.run(args(name="rm -rf"), self.ctx)

    def test_doctor_roda_sem_apply(self):
        with mock.patch.object(automation, "doctor_checks", return_value=[Check("x", OK, "bem")]):
            self.assertEqual(automation.run(args(name="doctor"), self.ctx), 0)
        self.assertIn("[ok]    x: bem", self.lines)

    def test_backup_config_simulacao_nao_cria_nada(self):
        self.seed_backups(0)
        automation.run(args(name="backup-config"), self.ctx)
        self.assertEqual(list_backups(self.ctx.paths), [])
        self.assertIn("[simulação]", self.lines[0])

    def test_backup_config_apply_cria_o_arquivo(self):
        write(self.ctx.paths.config_dir / "config.toml", "[core]\n")
        self.assertEqual(automation.run(args(name="backup-config", apply=True), self.ctx), 0)
        self.assertEqual(len(list_backups(self.ctx.paths)), 1)

    def test_backup_config_sem_nada_para_salvar_vira_erro_de_usuario(self):
        with self.assertRaisesRegex(UserError, "nada para salvar"):
            automation.run(args(name="backup-config", apply=True), self.ctx)

    def test_backup_config_diz_o_que_ficou_de_fora(self):
        write(self.root / "dotfiles" / "config.toml", "[core]\n")
        write(self.ctx.paths.state_file, "{}")
        try:
            self.ctx.paths.config_dir.symlink_to(self.root / "dotfiles")
        except (OSError, NotImplementedError):
            self.skipTest("sem link simbólico")
        automation.run(args(name="backup-config", apply=True), self.ctx)
        self.assertTrue(any("ignorado: " in line for line in self.lines), self.lines)

    def test_prune_exige_apply_e_yes(self):
        self.seed_backups(3)
        automation.run(args(name="prune-backups"), self.ctx)
        automation.run(args(name="prune-backups", apply=True), self.ctx)
        self.assertEqual(len(list_backups(self.ctx.paths)), 3)
        automation.run(args(name="prune-backups", apply=True, yes=True), self.ctx)
        self.assertEqual(len(list_backups(self.ctx.paths)), 1)

    def test_crontab_so_sugere(self):
        automation.run(args("crontab"), self.ctx)
        self.assertTrue(any("backup-config --apply" in line for line in self.lines))
        self.assertTrue(any("prune-backups --apply --yes" in line for line in self.lines))

    def test_crontab_nao_sugere_rotina_desligada(self):
        desligada = automation.Routine(
            "backup-config",
            "x",
            automation.Risk.REVERSIBLE,
            lambda c: 0,
            automation.Budget(enabled=False),
        )
        with mock.patch.dict(automation.ROUTINES, {"backup-config": desligada}):
            automation.run(args("crontab"), self.ctx)
        self.assertFalse(any("backup-config" in line for line in self.lines))
        self.assertTrue(any("prune-backups --apply --yes" in line for line in self.lines))

    def test_rotina_desligada_nao_roda_nem_com_yes(self):
        rodou = mock.Mock(return_value=0)
        desligada = automation.Routine(
            "doctor", "x", automation.Risk.READ, rodou, automation.Budget(enabled=False)
        )
        with mock.patch.dict(automation.ROUTINES, {"doctor": desligada}):
            with self.assertRaisesRegex(UserError, "desligada no orçamento"):
                automation.run(args(name="doctor", apply=True, yes=True), self.ctx)
        rodou.assert_not_called()

    def test_confirmacao_no_orcamento_exige_yes_em_rotina_reversivel(self):
        rodou = mock.Mock(return_value=0)
        exigente = automation.Routine(
            "backup-config", "x", automation.Risk.REVERSIBLE, rodou, automation.Budget(enabled=True)
        )
        with mock.patch.dict(automation.ROUTINES, {"backup-config": exigente}):
            automation.run(args(name="backup-config", apply=True), self.ctx)
            rodou.assert_not_called()
            self.assertIn("ação sensível", self.lines[-1])
            automation.run(args(name="backup-config", apply=True, yes=True), self.ctx)
        rodou.assert_called_once()

    def test_orcamento_embutido_e_valido_e_seguro_por_padrao(self):
        padrao = automation.Budget()
        self.assertFalse(padrao.enabled)
        self.assertFalse(padrao.allow_cellular_data)
        self.assertTrue(padrao.require_confirmation)
        for name, routine in automation.ROUTINES.items():
            self.assertTrue(routine.budget.enabled, name)
            self.assertFalse(routine.budget.allow_cellular_data, name)

    def test_validate_aceita_orcamento_completo_valido(self):
        b = automation.validate_budget(
            {
                "enabled": True,
                "max_attempts": 3,
                "cooldown_seconds": 600,
                "max_runtime_seconds": 120,
                "allow_cellular_data": False,
                "require_charging": True,
                "require_confirmation": True,
            },
            "x",
        )
        self.assertEqual((b.max_attempts, b.cooldown_seconds, b.require_charging), (3, 600, True))

    def test_validate_recusa_campo_desconhecido(self):
        with self.assertRaisesRegex(UserError, "campo desconhecido.*comando"):
            automation.validate_budget({"enabled": True, "comando": "rm -rf"}, "x")

    def test_validate_recusa_bool_onde_vai_numero(self):
        with self.assertRaisesRegex(UserError, "max_attempts: precisa ser inteiro"):
            automation.validate_budget({"max_attempts": True}, "x")

    def test_validate_recusa_numero_onde_vai_bool(self):
        with self.assertRaisesRegex(UserError, "enabled: precisa ser true ou false"):
            automation.validate_budget({"enabled": 1}, "x")
        with self.assertRaisesRegex(UserError, "allow_cellular_data: precisa ser true ou false"):
            automation.validate_budget({"allow_cellular_data": "sim"}, "x")

    def test_validate_recusa_fora_dos_limites(self):
        casos = {
            "max_attempts": (0, 6),
            "cooldown_seconds": (-1, 86_401),
            "max_runtime_seconds": (0, 3_601),
        }
        for campo, valores in casos.items():
            for valor in valores:
                with self.subTest(campo=campo, valor=valor):
                    with self.assertRaisesRegex(UserError, f"{campo}: use de"):
                        automation.validate_budget({campo: valor}, "x")

    def test_validate_aceita_os_limites_inclusivos(self):
        limites = {"max_attempts": 5, "cooldown_seconds": 0, "max_runtime_seconds": 1}
        b = automation.validate_budget(limites, "x")
        self.assertEqual((b.max_attempts, b.cooldown_seconds, b.max_runtime_seconds), (5, 0, 1))


class BudgetRuntimeTest(unittest.TestCase):
    """Os campos do orçamento valendo em `ryx automation run` (v2.1 §23)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.ctx, self.lines = make_ctx(Path(self._tmp.name))
        self.clock = 1_000_000.0
        patcher = mock.patch.object(automation, "_now", lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self._tmp.cleanup()

    def routine(self, fn, risk=Risk.REVERSIBLE, uses_network=False, **budget):
        budget = {"enabled": True, "require_confirmation": False, **budget}
        r = automation.Routine(
            "teste", "x", risk, fn, automation.validate_budget(budget, "teste"), uses_network
        )
        patcher = mock.patch.dict(automation.ROUTINES, {"teste": r})
        patcher.start()
        self.addCleanup(patcher.stop)
        return r

    def go(self):
        return automation.run(args(name="teste", apply=True), self.ctx)

    def history(self):
        return load_state(self.ctx.paths.state_file)["automation"]["teste"]

    def test_cooldown_pausa_e_libera_depois_do_prazo(self):
        rodou = mock.Mock(return_value=0)
        self.routine(rodou, cooldown_seconds=60)
        self.assertEqual(self.go(), 0)
        self.clock += 30
        with self.assertRaisesRegex(UserError, "em pausa.*espere 30s.*cooldown_seconds=60"):
            self.go()
        self.clock += 31
        self.assertEqual(self.go(), 0)
        self.assertEqual(rodou.call_count, 2)

    def test_cooldown_vale_tambem_depois_de_falha(self):
        falha = mock.Mock(side_effect=OSError("disco cheio"))
        self.routine(falha, cooldown_seconds=60)
        with self.assertRaisesRegex(OSError, "disco cheio"):
            self.go()
        self.assertEqual(self.history()["last_result"], "disco cheio")
        with self.assertRaisesRegex(UserError, "em pausa"):
            self.go()
        falha.assert_called_once()

    def test_relogio_que_voltou_nao_estica_a_pausa(self):
        self.routine(mock.Mock(return_value=0), cooldown_seconds=60)
        self.go()
        self.clock -= 10_000
        with self.assertRaisesRegex(UserError, "espere 60s"):
            self.go()

    def test_relogio_que_voltou_libera_depois_de_uma_pausa(self):
        self.routine(mock.Mock(return_value=0), cooldown_seconds=60)
        self.go()
        self.clock -= 10_000
        with self.assertRaisesRegex(UserError, "espere 60s"):
            self.go()
        self.clock += 61
        self.assertEqual(self.go(), 0)

    def test_pausa_vale_para_execucao_interrompida(self):
        # KeyboardInterrupt (Ctrl-C, SIGTERM) sai sem passar pelo registro final; sinal 9 também.
        self.routine(mock.Mock(side_effect=[KeyboardInterrupt, 0]), cooldown_seconds=60)
        with self.assertRaises(KeyboardInterrupt):
            self.go()
        with self.assertRaisesRegex(UserError, "em pausa"):
            self.go()

    def test_pausa_vale_enquanto_a_outra_execucao_ainda_roda(self):
        second = []

        def fn(_ctx):
            if second:
                return 0
            second.append("deixou rodar")
            with self.assertRaisesRegex(UserError, "em pausa"):
                self.go()
            second[0] = "recusada"
            return 0

        self.routine(fn, cooldown_seconds=60)
        self.assertEqual(self.go(), 0)
        self.assertEqual(second, ["recusada"])
        self.assertEqual(self.history()["last_result"], "ok")

    def test_sem_poder_gravar_a_pausa_a_rotina_nao_roda(self):
        rodou = mock.Mock(return_value=0)
        self.routine(rodou, cooldown_seconds=60)
        full = mock.patch.object(automation, "update_state", side_effect=OSError(28, "sem espaço"))
        with full, self.assertRaisesRegex(UserError, "sem isso a pausa não vale"):
            self.go()
        rodou.assert_not_called()

    def test_simulacao_respeita_a_pausa_e_nao_grava_historico(self):
        rodou = mock.Mock(return_value=0)
        self.routine(rodou, cooldown_seconds=60)
        automation.run(args(name="teste"), self.ctx)
        rodou.assert_not_called()
        self.assertFalse(self.ctx.paths.state_file.exists())

    def test_rotina_de_leitura_nao_grava_historico(self):
        self.routine(mock.Mock(return_value=0), risk=Risk.READ, cooldown_seconds=60)
        self.go()
        self.go()
        self.assertFalse(self.ctx.paths.state_file.exists())

    def test_require_charging_recusa_fora_da_tomada_e_sem_medida(self):
        rodou = mock.Mock(return_value=0)
        self.routine(rodou, require_charging=True)
        casos = {
            (False, "plugged=UNPLUGGED"): "fora da tomada: plugged=UNPLUGGED",
            (None, "termux-api não instalado"): "carga não medida",
        }
        for leitura, motivo in casos.items():
            with self.subTest(leitura=leitura):
                with mock.patch.object(
                    automation.capabilities, "read_charging", return_value=leitura
                ):
                    with self.assertRaisesRegex(UserError, f"exige carregador.*{motivo}"):
                        self.go()
        rodou.assert_not_called()
        with mock.patch.object(
            automation.capabilities, "read_charging", return_value=(True, "plugged=PLUGGED_AC")
        ):
            self.assertEqual(self.go(), 0)
        rodou.assert_called_once()

    def test_rotina_com_rede_nao_roda_sem_allow_cellular_data(self):
        rodou = mock.Mock(return_value=0)
        self.routine(rodou, uses_network=True)
        with self.assertRaisesRegex(UserError, "tipo de rede não é medido"):
            self.go()
        rodou.assert_not_called()
        self.routine(rodou, uses_network=True, allow_cellular_data=True)
        self.assertEqual(self.go(), 0)

    def test_max_attempts_tenta_de_novo_e_para_no_sucesso(self):
        fn = mock.Mock(side_effect=[1, OSError("rede"), 0])
        self.routine(fn, max_attempts=3)
        self.assertEqual(self.go(), 0)
        self.assertEqual(fn.call_count, 3)
        self.assertIn("tentativa 1/3 falhou: código 1; de novo", self.lines)
        self.assertIn("tentativa 2/3 falhou: rede; de novo", self.lines)
        self.assertEqual(self.history()["attempts"], 3)
        self.assertEqual(self.history()["last_result"], "ok")

    def test_tentativas_esgotadas_devolvem_o_ultimo_erro(self):
        fn = mock.Mock(side_effect=UserError("nada para salvar"))
        self.routine(fn, max_attempts=2)
        with self.assertRaisesRegex(UserError, "nada para salvar"):
            self.go()
        self.assertEqual(fn.call_count, 2)
        self.assertEqual(self.history()["attempts"], 2)

    def test_codigo_diferente_de_zero_sem_excecao_e_devolvido(self):
        self.routine(mock.Mock(return_value=3), max_attempts=2)
        self.assertEqual(self.go(), 3)
        self.assertEqual(self.history()["last_result"], "código 3")

    @unittest.skipUnless(hasattr(signal, "SIGALRM"), "sem SIGALRM nesta plataforma")
    def test_max_runtime_interrompe_a_tentativa(self):
        self.routine(lambda _ctx: time.sleep(5) or 0, max_runtime_seconds=1)
        start = time.monotonic()
        with self.assertRaisesRegex(UserError, "teste: tempo esgotado \\(1s\\)"):
            self.go()
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(self.history()["last_result"], "tempo esgotado (1s)")
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))

    def test_fora_da_thread_principal_avisa_que_o_limite_nao_vale(self):
        self.routine(mock.Mock(return_value=0))
        result = {}
        worker = threading.Thread(target=lambda: result.update(code=self.go()))
        worker.start()
        worker.join(10)
        self.assertEqual(result, {"code": 0})
        self.assertIn("aviso: limite de tempo não aplicado nesta plataforma", self.lines)

    def test_estado_corrompido_vira_erro_de_usuario(self):
        self.routine(mock.Mock(return_value=0), cooldown_seconds=60)
        write(self.ctx.paths.state_file, "{nao e json")
        with self.assertRaisesRegex(UserError, "ilegível"):
            self.go()

    def test_list_mostra_pausa_e_tomada(self):
        self.routine(mock.Mock(), cooldown_seconds=60, require_charging=True)
        automation.run(args("list"), self.ctx)
        linha = next(line for line in self.lines if line.startswith("teste "))
        self.assertIn("pausa de 60s, só na tomada", linha)


class BootTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.make("worker")
        self.path = boot.boot_file(self.ctx.paths.home)
        self.calls = []

    def make(self, profile, termux=True):
        self.ctx, self.lines = make_ctx(self.root, termux, {"worker": {"profile": profile}})

    def boot(self, action, apply=True, yes=True, code=0):
        def status(command, *_args, **_kwargs):
            self.calls.append(command)
            return None if code is None else (code, "")

        ns = Namespace(action="boot", boot_action=action, apply=apply, yes=yes)
        return automation._boot(self.ctx, ns, status)

    def test_instala_confere_e_remove(self):
        self.assertEqual(self.boot("install"), 0)
        self.assertEqual(boot.inspect(self.ctx.paths.home), boot.MANAGED)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o700)
        text = self.path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("#!/data/data/com.termux/files/usr/bin/sh\n"))
        self.assertTrue(text.endswith("/bin/python3 -P -m ryx tasks run --apply\n"))
        self.assertNotIn("wake-lock", text)
        self.assertEqual(self.boot("install"), 0)  # de novo, por cima do próprio
        self.assertEqual(self.boot("remove"), 0)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.boot("remove"), 0)
        self.assertIn("nada a fazer", self.lines[-1])

    def test_sem_apply_e_sem_yes_so_mostra(self):
        for flags in ({"apply": False}, {"yes": False}):
            self.boot("install", **flags)
            self.assertFalse(self.path.exists())
            self.assertIn("tasks run --apply", self.lines[-1])
        self.boot("install")
        self.boot("remove", apply=False)
        self.assertTrue(self.path.exists())

    def test_so_no_termux_e_nunca_no_perfil_pessoal(self):
        for make, why in ((("personal",), "personal"), (("worker", False), "só existe no Termux")):
            self.make(*make)
            with self.assertRaisesRegex(UserError, why):
                self.boot("install")
        info = replace(self.ctx.platform, prefix="/usr")  # Linux comum com PREFIX definido
        self.ctx = replace(self.ctx, platform=info)
        with self.assertRaisesRegex(UserError, "só existe no Termux"):
            self.boot("install")
        self.assertFalse(self.path.exists())

    def test_ryx_que_nao_roda_sem_pythonpath_e_recusado(self):
        for code in (1, None):
            with self.assertRaisesRegex(UserError, "não está instalado"):
                self.boot("install", code=code)
        self.assertEqual(self.calls[0][:3], ["env", "-u", "PYTHONPATH"])
        self.assertFalse(self.path.exists())

    def test_arquivo_alheio_ou_alterado_nao_e_tocado(self):
        self.boot("install")
        mine = self.path.read_text(encoding="utf-8")
        for text in ("#!/bin/sh\necho meu\n", mine + "echo extra\n", ""):
            write(self.path, text)
            for action in ("install", "remove"):
                with self.assertRaisesRegex(UserError, "não mexo"):
                    self.boot(action)
            self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_link_simbolico_nao_e_seguido(self):
        target = write(self.ctx.paths.home / "alvo", boot.render("/x", {}))
        self.path.parent.mkdir(parents=True)
        self.path.symlink_to(target)
        with self.assertRaisesRegex(UserError, "não mexo"):
            self.boot("remove")
        self.path.unlink()
        self.path.parent.rmdir()
        outside = self.root / "fora"
        outside.mkdir()
        self.path.parent.symlink_to(outside)
        with self.assertRaisesRegex(UserError, "fora do HOME"):
            self.boot("install")
        self.assertEqual(list(outside.iterdir()), [])

    def test_pastas_escolhidas_vao_no_script_sem_virar_comando(self):
        text = boot.render("/p", {"RYX_HOME": "/a b;$(id)", "XDG_STATE_HOME": "/s", "OUTRA": "x"})
        self.assertIn("export RYX_HOME='/a b;$(id)'\n", text)
        self.assertIn("export XDG_STATE_HOME=/s\n", text)
        self.assertNotIn("OUTRA", text)

    def test_status_nao_promete_o_que_nao_mede(self):
        self.boot("status")
        self.assertIn(boot.MISSING, self.lines[-1])
        self.boot("install")
        self.make("personal")
        self.boot("status")
        self.assertIn("o ryx não confere", self.lines[1])
        self.assertIn("aviso", self.lines[2])


if __name__ == "__main__":
    unittest.main()
