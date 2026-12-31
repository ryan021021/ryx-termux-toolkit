"""`ryx node diag`: cada motivo de falha entre dois aparelhos, sem rede de verdade."""

from __future__ import annotations

import unittest
from unittest import mock

from ryx.core.outcome import FAIL, OK, WARN
from ryx.modules import node
from ryx.network import mesh_diag, pairing
from ryx.network.errors import LinkError, MeshError
from ryx.network.identity import parse_public_key
from tests.unit.network.test_mesh import Base, key_line


class DiagTest(Base):
    def setUp(self):
        super().setUp()
        self.host_key = parse_public_key(key_line())
        self.pair(endpoint=pairing.make_endpoint("192.168.1.20", 8022, "u0_a1", self.host_key.line))
        self.used: list[str] = []

    def run_diag(self, addresses=("192.168.1.20",), closed=False, found="", reply=None):
        def resolver(_host, _port):
            self.used.append("resolver")
            if isinstance(addresses, Exception):
                raise addresses
            return list(addresses)

        def connector(_address, _port):
            self.used.append("connector")
            if closed:
                raise ConnectionRefusedError

        def scanner(_host, _port):
            self.used.append("scanner")
            return self.host_key.fingerprint if found == "" else found

        def caller(_paths, _peer, kind):
            self.used.append(kind)
            if isinstance(reply, Exception):
                raise reply
            return reply or {"ok": True, "result": {}}

        return mesh_diag.diagnose(self.paths, self.peer_id, resolver, connector, scanner, caller)

    def last(self, checks):
        return checks[-1].name, checks[-1].status

    def test_tudo_certo(self):
        checks = self.run_diag()
        self.assertEqual({check.status for check in checks}, {OK})
        self.assertEqual(self.last(checks), ("ryx", OK))

    def test_para_no_primeiro_problema(self):
        cases = (
            ({"addresses": OSError("x")}, "endereço", ["resolver"]),
            ({"addresses": ()}, "endereço", ["resolver"]),
            ({"closed": True}, "porta", ["resolver", "connector"]),
            ({"found": "SHA256:outra"}, "chave do sshd", ["resolver", "connector", "scanner"]),
        )
        for options, name, used in cases:
            with self.subTest(name=name, options=options):
                self.used.clear()
                checks = self.run_diag(**options)
                self.assertEqual(self.last(checks), (name, FAIL))
                self.assertTrue(checks[-1].fix)
                self.assertEqual(self.used, used)

    def test_par_revogado_nao_recebe_conexao(self):
        pairing.revoke(self.paths, self.home, self.peer_id)
        self.assertEqual(self.last(self.run_diag()), ("par", FAIL))
        self.assertEqual(self.used, [])

    def test_sem_keyscan_ainda_pergunta_ao_par(self):
        checks = self.run_diag(found=None)
        self.assertIn(("chave do sshd", WARN), [(c.name, c.status) for c in checks])
        self.assertEqual(self.last(checks), ("ryx", OK))

    def test_recusa_e_falha_do_ssh_aparecem_sem_controle_do_terminal(self):
        for reply in ({"ok": False, "error": "não\x1b[2J"}, LinkError("negado\x1b[2J")):
            checks = self.run_diag(reply=reply)
            self.assertEqual(self.last(checks), ("ryx", FAIL))
            self.assertNotIn("\x1b", checks[-1].detail)

    def test_rota(self):
        for addresses, kind in (
            (["192.168.0.2"], "local"),
            (["fe80::1%wlan0"], "local"),
            (["100.100.1.2"], "cgnat"),
            (["8.8.8.8"], "public"),
            (["192.168.0.2", "8.8.8.8"], "public"),
        ):
            self.assertEqual(mesh_diag.route(addresses), kind)

    def test_par_sem_endereco_ou_desconhecido(self):
        self.pair()  # de novo, agora sem endereço
        self.assertEqual(self.last(self.run_diag()), ("endereço", WARN))
        with self.assertRaisesRegex(MeshError, "desconhecido"):
            mesh_diag.diagnose(self.paths, "0" * 16)

    def test_leitor_da_chave_do_sshd(self):
        text = f"# 192.168.1.20 SSH-2.0\n192.168.1.20 {self.host_key.line}\n"
        done = mock.Mock(stdout=text.encode())
        with mock.patch.object(mesh_diag.subprocess, "run", return_value=done):
            self.assertEqual(mesh_diag.scan("192.168.1.20", 22), self.host_key.fingerprint)
        with mock.patch.object(mesh_diag.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIsNone(mesh_diag.scan("192.168.1.20", 22))

    def test_comando_sai_com_1_na_falha_e_nao_grava_presenca(self):
        checks = self.run_diag(closed=True)
        before = sorted(self.paths.state_dir.rglob("*"))
        with mock.patch.object(node.mesh_diag, "diagnose", return_value=checks):
            args = mock.Mock(action="diag", peer_id=self.peer_id)
            self.assertEqual(node.run(args, self.ctx), 1)
        self.assertIn("como resolver", "\n".join(self.lines))
        self.assertEqual(sorted(self.paths.state_dir.rglob("*")), before)


if __name__ == "__main__":
    unittest.main()
