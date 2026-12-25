"""O doctor confere o sshd quando há par autorizado no mesh (M8)."""

from __future__ import annotations

import unittest

from ryx import mesh
from ryx.modules import FAIL, OK, WARN, diagnostics
from tests.unit.test_mesh_tasks import Base


class DoctorTest(Base):
    def checks(self, ctx, settings):
        return {c.name: c for c in diagnostics.mesh_checks(ctx, lambda: settings)}

    def test_sshd_so_e_conferido_com_par_autorizado(self):
        weak = {"passwordauthentication": "yes"}
        found = self.checks(self.ctx_b, weak)
        self.assertEqual(found["sshd senha"].status, WARN)
        self.assertEqual(found["sshd escuta"].status, WARN)
        self.assertEqual(found["mesh"].status, OK)
        mesh.revoke(self.b, self.b.home, self.id_a.node_id, "cmd")
        self.assertEqual(self.checks(self.ctx_b, weak), {})

    def test_sshd_ilegivel_nao_vira_ok(self):
        self.assertIn("NÃO VERIFICADO", self.checks(self.ctx_b, None)["sshd config"].detail)

    def test_doctor_inclui_o_mesh_e_acusa_lista_de_pares_corrompida(self):
        mesh.mesh_files(self.b).peers.write_text("{", encoding="utf-8")
        found = {c.name: c for c in diagnostics.run_checks(self.ctx_b)}
        self.assertEqual(found["mesh"].status, FAIL)


if __name__ == "__main__":
    unittest.main()
