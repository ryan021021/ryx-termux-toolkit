"""O computador que abre o painel do celular: convite, túnel e permissão, sem rede nem janela."""

from __future__ import annotations

import argparse
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ryx.core.outcome import UserError
from ryx.core.state import save_state
from ryx.desktop import remote
from ryx.modules import node
from ryx.modules import remote as module
from ryx.network import access, fleet, guests, mesh_tasks, pairing, panel_app
from ryx.network.errors import MeshError
from ryx.network.identity import parse_public_key
from tests.helpers import make_ctx
from tests.unit.network.test_mesh import fake_identity, key_line

PC, PHONE = "a" * 16, "b" * 16
THERE = 40123


def pair(paths, peer_id, name, endpoint=None):
    line = key_line()
    print_of = parse_public_key(line).fingerprint
    plan = pairing.plan_pair(paths, peer_id, name, line, print_of, endpoint)
    pairing.apply_pair(paths, paths.home, plan, "cmd")


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx, self.lines = make_ctx(Path(tmp.name))
        self.paths = self.ctx.paths
        fake_identity(self.paths)

    def order(self, action, kind="painel", yes=True):
        args = argparse.Namespace(action=action, peer_id=PC, kind=kind, apply=yes, yes=yes)
        with mock.patch.object(access, "forced_command", return_value="cmd"):
            return node.run(args, self.ctx)

    def keys(self):
        return access.authorized_keys_path(self.paths.home).read_text(encoding="utf-8")


class PhoneSideTest(Base):
    """O lado do celular: quem pode, por onde e até quando."""

    def setUp(self):
        super().setUp()
        pair(self.paths, PC, "computador")

    def test_quem_entra_na_rede_nao_ganha_o_painel(self):
        self.assertNotIn("port-forwarding", self.keys())
        self.assertEqual(mesh_tasks.powers(PC, pairing.load_peers(self.paths)[PC]), [])
        with self.assertRaisesRegex(MeshError, "não liberado"):
            fleet.handlers(self.paths, None)["panel"](PC, {}, {"port": THERE})

    def test_simular_nao_muda_nada(self):
        before = self.keys()
        self.order("grant", yes=False)
        self.assertEqual(self.keys(), before)
        self.assertIn("desbloqueado", " ".join(self.lines))

    def test_a_linha_abre_so_a_porta_do_painel_e_fecha_ao_tirar(self):
        before = self.keys()
        self.order("grant")
        line = next(x for x in self.keys().splitlines() if "permitopen" in x)
        self.assertTrue(line.startswith("restrict,port-forwarding,"), line)
        self.assertEqual(line.count("permitopen"), 1)
        self.assertIn(f'permitopen="127.0.0.1:{panel_app.PORT}"', line)
        self.assertIn('permitlisten="127.0.0.1:1"', line)
        self.assertIn('command="', line)
        self.assertEqual(mesh_tasks.powers(PC, pairing.load_peers(self.paths)[PC]), ["painel"])
        self.order("deny")
        self.assertEqual(self.keys(), before)

    def test_revogar_leva_a_permissao_junto(self):
        self.order("grant")
        token = guests.issue(self.paths, PC, THERE)
        session = guests.redeem(self.paths, token, THERE)
        self.assertEqual(guests.who(self.paths, session, THERE), PC)
        pairing.revoke(self.paths, self.paths.home, PC, "cmd")
        self.assertIsNone(guests.who(self.paths, session, THERE))
        self.assertNotIn("permitopen", self.keys())
        self.assertNotIn("panel_port", pairing.load_peers(self.paths)[PC])

    def test_o_convite_diz_a_porta_e_recusa_porta_ruim(self):
        self.order("grant")
        peer = pairing.load_peers(self.paths)[PC]
        ask = fleet.handlers(self.paths, None)["panel"]
        found = ask(PC, peer, {"port": THERE})
        self.assertEqual(found["port"], panel_app.PORT)
        self.assertIsNotNone(guests.redeem(self.paths, found["token"], THERE))
        for port in (True, "40123", None, 80, 0, -1, 65536, 1.5, panel_app.PORT):
            with self.subTest(port), self.assertRaises(MeshError):
                ask(PC, peer, {"port": port})

    def test_porta_do_painel_que_mudou_pede_a_permissao_de_novo(self):
        self.order("grant")
        data = {"version": 1, "port": 9000, "session": "s" * 43}
        save_state(panel_app.key_path(self.paths), data)
        peer = pairing.load_peers(self.paths)[PC]
        with self.assertRaisesRegex(MeshError, "mudou"):
            fleet.handlers(self.paths, None)["panel"](PC, peer, {"port": THERE})


class GuestsTest(Base):
    def setUp(self):
        super().setUp()
        pair(self.paths, PC, "computador")
        mesh_tasks.grant(self.paths, PC, mesh_tasks.PANEL)

    def test_convite_vale_uma_vez_por_um_minuto_e_numa_porta(self):
        token = guests.issue(self.paths, PC, THERE, now=lambda: 1000)
        redeem = guests.redeem
        self.assertIsNone(redeem(self.paths, token, THERE + 1, now=lambda: 1001))
        self.assertIsNone(redeem(self.paths, "x" * 43, THERE, now=lambda: 1001))
        self.assertIsNone(redeem(self.paths, token, THERE, now=lambda: 1061))
        self.assertIsNone(redeem(self.paths, token, THERE, now=lambda: 900), "relógio para trás")
        self.assertIsNotNone(redeem(self.paths, token, THERE, now=lambda: 1001))
        self.assertIsNone(redeem(self.paths, token, THERE, now=lambda: 1002))

    def test_sessao_vence_em_doze_horas(self):
        token = guests.issue(self.paths, PC, THERE, now=lambda: 1000)
        session = guests.redeem(self.paths, token, THERE, now=lambda: 1000)
        end = 1000 + guests.SESSION_S
        self.assertEqual(guests.who(self.paths, session, THERE, now=lambda: end - 1), PC)
        self.assertIsNone(guests.who(self.paths, session, THERE, now=lambda: end))
        self.assertFalse(guests.knows(self.paths, THERE, now=lambda: end))

    def test_pedir_de_novo_nao_derruba_a_janela_aberta(self):
        session = guests.redeem(self.paths, guests.issue(self.paths, PC, THERE), THERE)
        guests.issue(self.paths, PC, THERE)
        self.assertEqual(guests.who(self.paths, session, THERE), PC)

    def test_nada_secreto_no_disco_e_arquivo_ruim_fecha(self):
        token = guests.issue(self.paths, PC, THERE)
        path = self.paths.state_dir / "painel-pares.json"
        self.assertNotIn(token, path.read_text(encoding="utf-8"))
        session = guests.redeem(self.paths, token, THERE)
        self.assertNotIn(session, path.read_text(encoding="utf-8"))
        good = json.loads(path.read_text(encoding="utf-8"))
        for bad in ("", "[]", "{", '{"a": 1}', json.dumps({PC: {**good[PC], "session": 5}})):
            with self.subTest(bad):
                path.write_text(bad, encoding="utf-8")
                self.assertIsNone(guests.who(self.paths, session, THERE))
                self.assertFalse(guests.knows(self.paths, 80))


class FakeSsh:
    def __init__(self, argv, **_more):
        self.argv, self.code = argv, None
        here = int(argv[argv.index("-L") + 1].split(":")[1])
        self.sock = socket.create_server(("127.0.0.1", here))

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        while self.code is None:
            remote.time.sleep(0.01)
        return self.code

    def terminate(self):
        self.code = 0
        self.sock.close()


class ComputerSideTest(Base):
    def setUp(self):
        super().setUp()
        where = pairing.make_endpoint("192.168.0.9", 8022, "u0_a1", key_line())
        pair(self.paths, PHONE, "galaxy", where)
        self.reply = {"ok": True, "result": {"port": 8765, "token": "t" * 43}}
        self.asked = []

    def call(self, _paths, peer_id, kind, body=None):
        self.asked.append((peer_id, kind, body))
        return self.reply

    def tunnel(self, start=FakeSsh):
        made = remote.Tunnel(self.paths, PHONE, call=self.call, start=start)
        self.addCleanup(made.close)
        return made

    def test_abre_pelo_ssh_sem_comando_e_com_chave_fixada(self):
        tunnel = self.tunnel()
        self.assertEqual(tunnel.open(), f"http://127.0.0.1:{tunnel.port}/?token={'t' * 43}")
        self.assertEqual(self.asked, [(PHONE, "panel", {"port": tunnel.port})])
        argv = tunnel._process.argv
        self.assertIn(f"127.0.0.1:{tunnel.port}:127.0.0.1:8765", argv)
        self.assertIn("-N", argv)
        self.assertIn("StrictHostKeyChecking=yes", argv)
        self.assertEqual(argv[-2:], ["--", "192.168.0.9"])
        first = tunnel._process
        tunnel.open()  # segunda janela: convite novo, mesmo caminho
        self.assertIs(tunnel._process, first)
        tunnel.close()
        self.assertFalse(tunnel.alive)

    def test_caiu_volta_pela_mesma_porta(self):
        with mock.patch.object(remote, "RETRY_S", 0.01):
            tunnel = self.tunnel()
            tunnel.open()
            first = tunnel._process
            first.terminate()
            end = remote.time.monotonic() + 5
            while tunnel._process is first and remote.time.monotonic() < end:
                remote.time.sleep(0.01)
            self.assertIsNot(tunnel._process, first)
            self.assertEqual(tunnel._process.argv, first.argv)

    def test_resposta_estranha_do_celular_nao_vira_endereco(self):
        bad = ({}, {"port": 80, "token": "t" * 43}, {"port": 8765, "token": "a b&c=" * 5},
               {"port": 8765, "token": 5}, {"port": True, "token": "t" * 43}, "x")  # fmt: skip
        for result in bad:
            with self.subTest(result), self.assertRaisesRegex(MeshError, "não entendi"):
                self.reply = {"ok": True, "result": result}
                self.tunnel().open()

    def test_sem_permissao_diz_onde_dar(self):
        self.reply = {"ok": False, "error": "painel não liberado para este par"}
        with self.assertRaisesRegex(MeshError, "no celular, toque em Rede"):
            self.tunnel().open()

    def test_ssh_que_morre_vira_recado(self):
        dead = mock.Mock(**{"poll.return_value": 255})
        with self.assertRaisesRegex(MeshError, "confira o Wi-Fi"):
            self.tunnel(start=lambda *_a, **_k: dead).open()

    def test_porta_que_o_navegador_nao_bloqueia(self):
        for _ in range(20):
            self.assertIn(remote.free_port(), range(20000, 32000))

    def test_escolhe_pelo_nome(self):
        self.assertEqual(remote.pick(self.paths, None), PHONE)
        self.assertEqual(remote.pick(self.paths, "galaxy"), PHONE)
        args = argparse.Namespace(action="open", phone="outro")
        with self.assertRaisesRegex(UserError, "não conheço"):
            module.run(args, self.ctx)
        self.assertEqual(module.run(argparse.Namespace(action="list"), self.ctx), 0)
        self.assertIn(f"galaxy ({PHONE})", self.lines)

    def test_janela_com_perfil_proprio(self):
        started = []
        with mock.patch.object(remote, "browser", return_value="/usr/bin/chromium"):
            remote.show(self.paths, PHONE, "http://127.0.0.1:1/", lambda a, **_k: started.append(a))
        self.assertIn("--app=http://127.0.0.1:1/", started[0])
        profile = next(x for x in started[0] if x.startswith("--user-data-dir="))
        self.assertIn(str(self.paths.state_dir), profile)


class WindowTextTest(unittest.TestCase):
    def test_so_diz_o_que_foi_medido(self):
        try:
            from ryx.desktop.remote_window import summary
        except ImportError:
            self.skipTest("este Python não tem tkinter")
        self.assertIn("Fora do ar", summary({"online": False, "facts": {}}))
        self.assertEqual(summary({"online": True, "facts": {}}), "No ar")
        facts = {"battery_percent": 80, "charging": True, "mem_available_mb": 2048}
        said = summary({"online": True, "facts": facts})
        self.assertEqual(said, "No ar: bateria 80%, na tomada, 2.0 GB de memória livre")


if __name__ == "__main__":
    unittest.main()
