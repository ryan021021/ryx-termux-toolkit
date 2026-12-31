"""Regras do agendador (ADR-0008): quem é excluído, por quê, e em que ordem ficam os outros."""

from __future__ import annotations

import itertools
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from ryx.core import config
from ryx.core.profiles import PROFILES
from ryx.work import facts, scheduler
from ryx.work.scheduler import HEAVY, LIGHT, Candidate, Facts, Requirements
from tests.helpers import FIXTURES, REPO, write

EASY = Requirements(LIGHT, min_memory_mb=32, min_disk_mb=10)
HARD = Requirements(HEAVY, min_memory_mb=512)
PC = Facts("worker", False, 4000, 9000, open_tasks=0)
PHONE = Facts("personal", True, 900, 9000, 80, False, 30.0, 0)


def codes(needs, found, capabilities=None):
    return [r.code for r in scheduler.judge(needs, found, capabilities or {}).refusals]


def candidate(name, found, local=False, needs=EASY):
    return Candidate(name, name, local, found, scheduler.judge(needs, found, {}))


class ExclusaoTest(unittest.TestCase):
    def test_cada_limite_exclui_com_o_motivo(self):
        cases = {
            "memória": replace(PHONE, mem_available_mb=287),
            "disco": replace(PHONE, disk_free_mb=9),
            "bateria": replace(PHONE, battery_percent=49),
            "temperatura": replace(PHONE, temperature_c=38.1),
            "fila": replace(PHONE, open_tasks=2),
        }
        self.assertEqual(codes(EASY, PHONE), [])
        for code, found in cases.items():
            with self.subTest(code=code):
                verdict = scheduler.judge(EASY, found, {})
                self.assertEqual([r.code for r in verdict.refusals], [code])
                self.assertTrue(verdict.retry)

    def test_no_limite_exato_passa(self):
        edge = Facts("personal", True, 288, 10, 50, False, 38.0, 1)
        self.assertEqual(codes(EASY, edge), [])

    def test_na_tomada_o_nivel_nao_conta_mas_a_temperatura_sim(self):
        plugged = replace(PHONE, battery_percent=5, charging=True)
        self.assertEqual(codes(EASY, plugged), [])
        self.assertEqual(codes(EASY, replace(plugged, temperature_c=50.0)), ["temperatura"])

    def test_carga_nao_medida_conta_como_fora_da_tomada(self):
        self.assertEqual(
            codes(EASY, replace(PHONE, battery_percent=10, charging=None)), ["bateria"]
        )

    def test_perfil_pessoal_nega_tarefa_pesada_mesmo_folgado(self):
        verdict = scheduler.judge(HARD, replace(PC, profile="personal"), {})
        self.assertEqual([r.code for r in verdict.refusals], ["perfil"])
        self.assertFalse(verdict.retry)
        self.assertEqual(codes(HARD, PC), [])

    def test_pouca_memoria_aperta_o_perfil(self):
        small = replace(PHONE, profile="worker", mem_total_mb=scheduler.LOW_MEMORY_MB)
        verdict = scheduler.judge(HARD, small, {})
        self.assertIn("pouca memória", verdict.refusals[0].detail)
        self.assertEqual(codes(EASY, small), [])
        self.assertEqual(codes(EASY, replace(small, open_tasks=1)), ["fila"])
        big = replace(small, mem_total_mb=scheduler.LOW_MEMORY_MB + 1)
        self.assertEqual(codes(HARD, big), [])
        self.assertEqual(codes(EASY, replace(big, open_tasks=1)), [])

    def test_memoria_total_nao_medida_nao_muda_o_perfil(self):
        self.assertIs(scheduler.limits(PC), PROFILES["worker"])
        self.assertIsNone(scheduler.limits(replace(PC, profile="turbo")))

    def test_memoria_total_atravessa_a_rede(self):
        sent = replace(PC, mem_total_mb=1900)
        self.assertEqual(scheduler.read_facts(sent.as_dict()).mem_total_mb, 1900)
        old = {k: v for k, v in sent.as_dict().items() if k != "mem_total_mb"}
        self.assertIsNone(scheduler.read_facts(old).mem_total_mb)  # nó de versão anterior

    def test_tipo_sem_peso_declarado_e_pesado(self):
        self.assertEqual(codes(Requirements(), PHONE), ["perfil"])

    def test_perfil_desconhecido_nunca_serve(self):
        for profile in (None, "turbo"):
            self.assertEqual(codes(EASY, replace(PC, profile=profile)), ["perfil"])

    def test_capacidade_so_serve_se_for_supported(self):
        needs = Requirements(LIGHT, capabilities=("command.git",))
        self.assertEqual(codes(needs, PC, {"command.git": "SUPPORTED"}), [])
        for state in ("UNSUPPORTED", "UNKNOWN", "NEEDS_CONFIGURATION", "TEMPORARILY_UNAVAILABLE"):
            with self.subTest(state=state):
                verdict = scheduler.judge(needs, PC, {"command.git": state})
                self.assertFalse(verdict.ok)
                self.assertEqual(verdict.retry, state == "TEMPORARILY_UNAVAILABLE")
        self.assertEqual(codes(needs, PC), ["capacidade"])

    def test_medida_ausente_passa_na_leve_com_aviso_e_exclui_a_pesada(self):
        blind = Facts("worker", True)
        verdict = scheduler.judge(EASY, blind, {})
        everything = ("memória", "disco", "bateria", "temperatura", "fila")
        self.assertTrue(verdict.ok)
        self.assertEqual(verdict.unknown, everything)
        self.assertEqual(tuple(codes(HARD, blind)), everything)

    def test_sem_saber_se_e_movel_conta_como_movel(self):
        self.assertIn("bateria", codes(HARD, replace(PC, mobile=None)))
        self.assertEqual(codes(HARD, replace(PC, mobile=False)), [])

    def test_motivo_permanente_impede_o_retry(self):
        verdict = scheduler.judge(HARD, replace(PHONE, battery_percent=1), {})
        self.assertFalse(verdict.retry)


class OrdemTest(unittest.TestCase):
    def order(self, *found):
        results = {
            tuple(c.node_id for c in scheduler.rank(p)) for p in itertools.permutations(found)
        }
        self.assertEqual(len(results), 1, "a ordem de entrada mudou a escolha")
        return list(results.pop())

    def test_poupa_o_aparelho_pessoal(self):
        busy = replace(PC, open_tasks=4, mem_available_mb=1000)
        big = replace(PC, profile="dedicated")
        order = self.order(
            candidate("celular", PHONE, local=True), candidate("pc", busy), candidate("srv", big)
        )
        self.assertEqual(order, ["srv", "pc", "celular"])

    def test_criterios_seguintes_em_ordem(self):
        phone = replace(PHONE, profile="worker")
        pairs = [
            (candidate("z", replace(phone, charging=True)), candidate("a", phone, local=True)),
            (candidate("z", replace(PC, open_tasks=3), local=True), candidate("a", PC)),
            (
                candidate("z", replace(PC, open_tasks=3)),
                candidate("a", replace(PC, open_tasks=None)),
            ),
            (candidate("z", PC), candidate("a", replace(PC, open_tasks=1, mem_available_mb=9999))),
            (candidate("z", replace(PC, mem_available_mb=5000)), candidate("a", PC)),
            (candidate("a", PC), candidate("z", PC)),
        ]
        for index, (better, worse) in enumerate(pairs):
            with self.subTest(index=index):
                self.assertEqual(self.order(better, worse), [better.node_id, worse.node_id])

    def test_excluido_nao_entra_e_a_explicacao_diz_o_motivo(self):
        low = candidate("celular", replace(PHONE, battery_percent=10))
        gone = scheduler.excluded("x", "x", "rede", "não respondeu", True)
        self.assertEqual(scheduler.rank([low, gone]), [])
        self.assertIn("bateria em 10%", scheduler.explain(low))
        self.assertEqual(scheduler.explain(gone), "excluído: não respondeu")
        text = scheduler.explain(candidate("pc", replace(PC, open_tasks=None)))
        self.assertIn("não medido: fila", text)


class LeituraTest(unittest.TestCase):
    def test_ida_e_volta(self):
        self.assertEqual(scheduler.read_facts(json.loads(json.dumps(PHONE.as_dict()))), PHONE)

    def test_valor_absurdo_do_par_vira_desconhecido(self):
        self.assertEqual(scheduler.read_facts(None), Facts())
        bad = {
            "profile": ["dedicated"],
            "mobile": "não",
            "mem_available_mb": True,
            "disk_free_mb": -1,
            "battery_percent": 900,
            "charging": 1,
            "temperature_c": float("nan"),
            "open_tasks": "0",
        }
        self.assertEqual(scheduler.read_facts(bad), Facts())
        self.assertEqual(scheduler.read_facts({"mem_available_mb": 10**400}), Facts())


class MedidaTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def measure(self, out, is_termux=True, code=0, meminfo="MemAvailable: 972800 kB\n"):
        path = write(self.root / "meminfo", meminfo)
        reply = None if out is None else (code, out)
        return facts.measure_facts(
            is_termux, "personal", self.root / "a" / "b", 0, str, lambda _argv: reply, path
        )

    def test_memoria_total_vem_do_kernel(self):
        found = self.measure(None, meminfo="MemTotal: 1945600 kB\nMemAvailable: 972800 kB\n")
        self.assertEqual((found.mem_total_mb, found.mem_available_mb), (1900, 950))

    def test_perfil_simulado_do_a15(self):
        raw = json.loads((FIXTURES / "profile_a15.json").read_text(encoding="utf-8"))
        found = self.measure(raw["commands"]["termux-battery-status"]["stdout"])
        self.assertEqual(
            (found.battery_percent, found.charging, found.temperature_c, found.mem_available_mb),
            (100, True, 29.0, 950),
        )
        self.assertEqual(codes(EASY, found), [])
        self.assertEqual(codes(HARD, found), ["perfil"])

    def test_bateria_que_nao_responde_fica_desconhecida(self):
        for out, code in ((None, 0), ("", 0), ("[]", 0), ('{"percentage": 80}', 1)):
            with self.subTest(out=out, code=code):
                found = self.measure(out, code=code)
                self.assertEqual(
                    (found.battery_percent, found.charging, found.temperature_c), (None,) * 3
                )
        partial = self.measure('{"percentage": 80, "plugged": "", "temperature": 1e999}')
        self.assertEqual((partial.battery_percent, partial.charging), (80, None))
        self.assertIsNone(partial.temperature_c)

    def test_fora_do_termux_nao_roda_o_comando_da_bateria(self):
        def boom(_argv):
            raise AssertionError("não devia rodar")

        nada = self.root / "nada"
        found = facts.measure_facts(False, "worker", self.root, 3, str, boom, nada, nada)
        self.assertEqual((found.mobile, found.mem_available_mb, found.open_tasks), (None, None, 3))
        self.assertIsInstance(found.disk_free_mb, int)

    def test_notebook_mesa_e_bateria_de_periferico(self):
        supply = self.root / "supply"
        supply.mkdir()
        write(supply / "AC" / "type", "Mains\n")
        write(supply / "a_mouse" / "type", "Battery\n")
        write(supply / "a_mouse" / "scope", "Device\n")
        self.assertEqual(facts.read_supply(supply), (False, None, None))
        write(supply / "BAT0" / "type", "Battery\n")
        cases = {
            ("41", "Discharging"): (True, 41, False),
            ("80", "Charging"): (True, 80, True),
            ("100", "Full"): (True, 100, True),
            ("x", "Unknown"): (True, None, None),
            ("900", ""): (True, None, None),
        }
        for (level, state), expected in cases.items():
            with self.subTest(level=level, state=state):
                write(supply / "BAT0" / "capacity", level + "\n")
                write(supply / "BAT0" / "status", state + "\n")
                self.assertEqual(facts.read_supply(supply), expected)

    def test_duas_baterias_uma_parada_e_outra_gastando_nao_e_tomada(self):
        supply = self.root / "duas"
        for name, level, state in (("BAT0", "90", "Not charging"), ("BAT1", "20", "Discharging")):
            for field, value in (("type", "Battery"), ("capacity", level), ("status", state)):
                write(supply / name / field, value + "\n")
        self.assertEqual(facts.read_supply(supply), (True, 20, False))
        write(supply / "BAT1" / "status", "Charging\n")
        self.assertEqual(facts.read_supply(supply), (True, 90, True))


class ConfigTest(unittest.TestCase):
    def test_perfil_padrao_e_validacao(self):
        loaded = config.load_config([REPO / "config" / "default.toml"])
        self.assertEqual(loaded.get("worker", "profile"), "personal")
        self.assertEqual(config.validate({"worker": {"profile": "dedicated"}}), [])
        self.assertIn("use um de", config.validate({"worker": {"profile": "turbo"}})[0])


if __name__ == "__main__":
    unittest.main()
