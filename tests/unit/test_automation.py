import tempfile
import unittest
from argparse import Namespace
from datetime import datetime
from pathlib import Path
from unittest import mock

from ryx.backup import create_backup, list_backups
from ryx.modules import OK, Check, UserError
from ryx.modules import automation
from ryx.permissions import Risk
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


if __name__ == "__main__":
    unittest.main()
