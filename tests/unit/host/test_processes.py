"""Quanto cada serviço usa, contando tudo o que ele abriu."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ryx.host import processes
from tests.helpers import IS_WINDOWS


def item(pid, parent, memory, name="x"):
    return {"pid": pid, "parent": parent, "memory_mb": memory, "name": name}


FOUND = [
    item(1, 0, 1, "runsvdir"),
    item(10, 1, 5, "sh"),
    item(11, 10, 900, "ollama"),
    item(12, 11, 1500, "ollama"),
    item(20, 1, 40, "python"),
    item(30, 1, 2000, "node"),
]


class TreeTest(unittest.TestCase):
    def test_junta_filhos_e_netos_e_ignora_quem_saiu(self):
        found = processes.trees(FOUND, {"ollama": 10, "painel": 20, "morto": 99})
        self.assertEqual(sorted(found["ollama"]), [10, 11, 12])
        self.assertEqual((found["painel"], found["morto"]), ([20], []))

    def test_volta_de_pais_nao_prende(self):
        ring = [item(1, 2, 1), item(2, 1, 1)]
        self.assertEqual(sorted(processes.trees(ring, {"a": 1})["a"]), [1, 2])

    def test_quem_mais_pesa_e_o_servico_inteiro(self):
        self.assertEqual(processes.heaviest(FOUND, {"ollama": 10}), "ollama, com 2405 MB")
        self.assertEqual(processes.heaviest(FOUND, {}), "ollama, com 2400 MB")
        self.assertIsNone(processes.heaviest([], {"ollama": 10}))

    @unittest.skipIf(IS_WINDOWS, "não há /proc no Windows")
    def test_le_o_pai_mesmo_com_parenteses_no_nome(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "42"
            folder.mkdir()
            rest = " ".join(["S", "7", *["0"] * 9, "100", "50", *["0"] * 6, "0"])
            (folder / "stat").write_text(f"42 (a) b (c) {rest}\n")
            (folder / "statm").write_text("100 50 0 0 0 0 0\n")
            (found,) = processes.read(Path(tmp), 10.0)
        self.assertEqual((found["pid"], found["parent"]), (42, 7))


class PulseTest(unittest.TestCase):
    def test_pulso_soma_por_servico(self):
        from ryx.dashboard.panel_data import Service

        items = [{**one, "cpu_percent": 1.5} for one in FOUND]
        service = mock.Mock()
        service.ctx.platform.prefix, service.ctx.platform.is_termux = "/usr", True
        with mock.patch("ryx.host.services.Runit.pids", return_value={"ollama": 10, "morto": 99}):
            found = Service._service_use(service, items)
        self.assertEqual(found, {"ollama": {"memory_mb": 2405, "cpu_percent": 4.5}})
        service.ctx.platform.is_termux = False
        self.assertEqual(Service._service_use(service, items), {})


if __name__ == "__main__":
    unittest.main()
