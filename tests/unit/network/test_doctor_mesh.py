"""O doctor confere o sshd quando há par autorizado no mesh (M8)."""

from __future__ import annotations

import unittest

from ryx.core.outcome import FAIL, OK, WARN
from ryx.modules import diagnostics
from ryx.network import mesh
from tests.unit.network.test_mesh_tasks import Base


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

    def test_chave_solta_avisa_mesmo_de_par_revogado(self):
        path = mesh.authorized_keys_path(self.b.home)
        path.write_text(self.id_a.key.line + " solta\n" + path.read_text(encoding="utf-8"))
        name = f"mesh chave {self.id_a.node_id}"
        found = self.checks(self.ctx_b, {"passwordauthentication": "no"})[name]
        self.assertEqual(found.status, WARN)
        self.assertIn("linha 1", found.detail)
        self.assertNotIn(self.id_a.key.line.split()[1], found.detail)
        mesh.revoke(self.b, self.b.home, self.id_a.node_id, "cmd")
        self.assertIn("revogado", self.checks(self.ctx_b, None)[name].detail)

    def test_sshd_ilegivel_nao_vira_ok(self):
        self.assertIn("NÃO VERIFICADO", self.checks(self.ctx_b, None)["sshd config"].detail)

    def test_doctor_inclui_o_mesh_e_acusa_lista_de_pares_corrompida(self):
        mesh.mesh_files(self.b).peers.write_text("{", encoding="utf-8")
        found = {c.name: c for c in diagnostics.run_checks(self.ctx_b)}
        self.assertEqual(found["mesh"].status, FAIL)


if __name__ == "__main__":
    unittest.main()
