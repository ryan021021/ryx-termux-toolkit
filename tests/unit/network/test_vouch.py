"""QR do computador e a rede inteira: três aparelhos, com a RPC de verdade num cabo falso."""

from __future__ import annotations

import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ryx.desktop import remote
from ryx.network import access, fleet, invite, joining, mesh_tasks, pairing, qr, vouch, wire
from ryx.network.errors import LinkError, MeshError
from ryx.network.identity import load_identity
from tests.helpers import make_ctx
from tests.unit.network.test_mesh import fake_identity, key_line


def join(a, b, host=None, can_enter=True, name="b"):
    """`a` registra `b`; com `host`, `a` sabe chamar `b`."""
    who = load_identity(b.paths)
    where = pairing.make_endpoint(host, 8022, "u0_a1", key_line()) if host else None
    plan = pairing.plan_pair(a.paths, who.node_id, name, who.key.line, who.key.fingerprint, where)
    pairing.apply_pair(a.paths, a.paths.home, plan, "cmd", calls_only=not can_enter)
    return who.node_id


class NetworkTest(unittest.TestCase):
    """pc → a → b. O pc só conhece `a`; `a` e `b` já são pares."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.nodes = {}
        for name in ("pc", "a", "b"):
            ctx, _ = make_ctx(Path(tmp.name) / name)
            fake_identity(ctx.paths)
            setattr(self, name, ctx)
            self.nodes[load_identity(ctx.paths).node_id] = ctx
        self.pc_id, self.a_id, self.b_id = self.nodes
        join(self.pc, self.a, "192.168.0.10", can_enter=False)
        join(self.a, self.pc)
        join(self.a, self.b, "192.168.0.11")
        join(self.b, self.a, "192.168.0.10")
        patcher = mock.patch.object(access, "forced_command", return_value="cmd")
        patcher.start()
        self.addCleanup(patcher.stop)
        vouch.open_panel(self.a, self.pc_id)

    def call(self, paths, peer_id, kind, body=None, **_more):
        """O que o ssh faria: entrega ao outro nó, com o id de quem chama."""
        me = load_identity(paths).node_id
        there = self.nodes[peer_id]
        message = wire.new_message(kind, time.time, body)
        found = vouch.handlers(there, call=self.call)
        key = load_identity(paths).key.fingerprint
        reply = wire.handle_rpc(
            there.paths, me, json.dumps(message).encode(), "t", handlers=found, key=key
        )
        return json.loads(json.dumps(reply))

    def bring(self):
        return vouch.bring(self.pc, self.a_id, call=self.call)

    def test_sem_a_permissao_no_outro_celular_nada_entra(self):
        [row] = self.bring()
        self.assertEqual((row["name"], row["state"]), ("b", vouch.REFUSED))
        self.assertIn("não liberado", row["detail"])
        self.assertNotIn(self.pc_id, pairing.load_peers(self.b.paths))
        self.assertNotIn(self.b_id, pairing.load_peers(self.pc.paths))

    def test_com_a_permissao_o_pc_chega_ao_outro(self):
        mesh_tasks.grant(self.b.paths, self.a_id, mesh_tasks.INTRODUCE)
        self.assertEqual([row["state"] for row in self.bring()], [vouch.NEW])
        there = pairing.load_peers(self.b.paths)[self.pc_id]
        self.assertEqual(mesh_tasks.powers(self.pc_id, there), [mesh_tasks.PANEL])
        self.assertEqual(there["via"], self.a_id)
        self.assertNotIn("endpoint", there)
        here = pairing.load_peers(self.pc.paths)[self.b_id]
        self.assertEqual((here["endpoint"]["host"], here["via"]), ("192.168.0.11", self.a_id))
        self.assertTrue(here["calls_only"])
        self.assertEqual([row["state"] for row in self.bring()], [vouch.KNOWN])

    def test_quem_nao_abre_o_painel_de_a_nao_pede_a_rede(self):
        mesh_tasks.grant(self.b.paths, self.a_id, mesh_tasks.INTRODUCE)
        mesh_tasks.deny(self.a.paths, self.pc_id, mesh_tasks.PANEL)
        with self.assertRaisesRegex(MeshError, "não liberado"):
            self.bring()

    def test_o_que_a_pessoa_tirou_no_b_nao_volta_pela_rede(self):
        mesh_tasks.grant(self.b.paths, self.a_id, mesh_tasks.INTRODUCE)
        self.bring()
        mesh_tasks.deny(self.b.paths, self.pc_id, mesh_tasks.PANEL)
        self.bring()
        self.assertEqual(
            mesh_tasks.powers(self.pc_id, pairing.load_peers(self.b.paths)[self.pc_id]), []
        )
        pairing.revoke(self.b.paths, self.b.paths.home, self.pc_id, "cmd")
        [row] = self.bring()
        self.assertEqual(row["state"], vouch.REFUSED)
        self.assertEqual(pairing.load_peers(self.b.paths)[self.pc_id]["state"], "REVOKED")

    def test_tirar_quem_trouxe_tira_quem_veio(self):
        mesh_tasks.grant(self.b.paths, self.a_id, mesh_tasks.INTRODUCE)
        self.bring()
        pairing.revoke(self.b.paths, self.b.paths.home, self.a_id, "cmd")
        gone = pairing.load_peers(self.b.paths)[self.pc_id]
        self.assertEqual(gone["state"], "REVOKED")
        self.assertNotIn("grants", gone)
        keys = access.authorized_keys_path(self.b.paths.home).read_text(encoding="utf-8")
        self.assertNotIn("permitopen", keys)

    def test_celular_fora_do_ar_nao_derruba_os_outros(self):
        del self.nodes[self.b_id]
        with mock.patch.object(self, "call", side_effect=self.call) as fake:
            real = fake.side_effect

            def flaky(paths, peer_id, kind, body=None, **more):
                if peer_id == self.b_id:
                    raise LinkError("tempo esgotado")
                return real(paths, peer_id, kind, body, **more)

            fake.side_effect = flaky
            [row] = self.bring()
        self.assertEqual(row["detail"], "não respondeu")

    def test_cartao_de_fora_da_rede_ou_estragado_nao_entra_no_pc(self):
        good = fleet.read_card(
            vouch.card_of(self.b_id, pairing.load_peers(self.a.paths)[self.b_id])
        )
        good.pop("card")
        far = fleet.make_card({**good, "host": "8.8.8.8"})
        rows = [{"name": "x", "card": far, "error": ""}, {"name": "y", "card": "lixo"}, 5, {}]
        found = vouch.bring(
            self.pc, self.a_id, call=lambda *_a, **_k: {"ok": True, "result": {"others": rows}}
        )
        self.assertEqual([row["state"] for row in found], [vouch.REFUSED] * 2)
        self.assertNotIn(self.b_id, pairing.load_peers(self.pc.paths))


class ScanTest(unittest.TestCase):
    """O PC mostra, o celular lê e atende. Aqui os dois falam por 127.0.0.1."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pc, _ = make_ctx(Path(tmp.name) / "pc")
        self.phone, _ = make_ctx(Path(tmp.name) / "phone")
        for ctx in (self.pc, self.phone):
            fake_identity(ctx.paths)
        phone_card = fleet.make_card(
            {"id": load_identity(self.phone.paths).node_id, "name": "galaxy",
             "key": load_identity(self.phone.paths).key.line, "host": "127.0.0.1",
             "port": 8022, "user": "u0_a1", "hostkey": key_line()}
        )  # fmt: skip
        real = joining.own_card

        def card(ctx, _host):
            return phone_card if ctx is self.phone else real(ctx, None)

        place = (remote.free_port(), b"segredo8")  # o Windows reserva faixas de porta
        for module, name, value in (
            (joining, "own_card", card),
            (joining, "settle", lambda *_a: ""),
            (invite, "new_place", lambda: place),
        ):
            patcher = mock.patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(access, "forced_command", return_value="cmd")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.here = joining.Joining(self.pc, loopback=True)
        self.there = joining.Joining(self.phone, loopback=True)
        self.addCleanup(self.here.close)
        self.addCleanup(self.there.close)

    def until(self, side, *states, limit=20):
        end = time.monotonic() + limit
        while side.state()["state"] not in states:
            self.assertLess(time.monotonic(), end, side.state())
            time.sleep(0.02)
        return side.state()

    def scanned(self):
        code = self.here.offer("127.0.0.1")["code"]
        text = invite.PREFIX + code.replace("-", "")
        self.assertEqual(len(qr.make(text)), 25)
        self.assertTrue(self.there.scan(text)["seeking"])
        return self.until(self.there, invite.ASKED)

    def test_ler_aceitar_e_ja_poder_abrir_o_painel(self):
        asked = self.scanned()
        self.assertEqual((asked["name"], asked["from"]), ("computador", ""))
        self.there.answer("panel")
        self.until(self.here, joining.JOINED)
        self.until(self.there, joining.JOINED)
        pc_id = load_identity(self.pc.paths).node_id
        peer = pairing.load_peers(self.phone.paths)[pc_id]
        self.assertEqual(mesh_tasks.powers(pc_id, peer), [mesh_tasks.PANEL])
        self.assertEqual(
            [p["name"] for p in pairing.load_peers(self.pc.paths).values()], ["galaxy"]
        )

    def test_so_entrar_nao_da_permissao(self):
        self.scanned()
        self.there.answer("yes")
        self.until(self.here, joining.JOINED)
        pc_id = load_identity(self.pc.paths).node_id
        peer = pairing.load_peers(self.phone.paths)[pc_id]
        self.assertEqual(mesh_tasks.powers(pc_id, peer), [])

    def test_nao_e_nao(self):
        self.scanned()
        self.there.answer("no")
        self.assertIn("disse não", self.until(self.here, joining.FAILED)["detail"])
        self.assertEqual(pairing.load_peers(self.pc.paths), {})
        self.assertEqual(pairing.load_peers(self.phone.paths), {})

    def test_impostor_na_mesma_porta_nao_entra_nem_atrapalha(self):
        code = self.here.offer("127.0.0.1")["code"]
        _host, port, _secret = invite.read_code(code, loopback=True)
        with socket.create_server(("127.0.0.1", port)) as liar:
            liar.settimeout(15)
            heard = []

            def lie():
                sock, _ = liar.accept()
                with sock:
                    heard.append(sock.recv(4096))
                    sock.sendall(b'{"state": "ACCEPTED", "card": "x", "mac": "%s"}\n' % (b"0" * 64))

            thread = threading.Thread(target=lie, daemon=True)
            thread.start()
            thread.join(15)
            time.sleep(0.2)
        self.assertEqual(self.here.state()["state"], joining.OFFERING)
        self.assertEqual(pairing.load_peers(self.pc.paths), {})
        self.there.scan(code)
        self.until(self.there, invite.ASKED)

    def test_fechar_a_oferta_para_de_procurar(self):
        self.here.offer("127.0.0.1")
        self.here.close()
        self.assertEqual(self.here.state()["state"], joining.IDLE)
        self.assertIsNone(self.here.state()["code"])

    def test_procura_so_na_propria_rede(self):
        asked = set()

        class Quiet(socket.socket):
            def connect_ex(self, where):
                asked.add(where[0])
                return 0

        with mock.patch.object(invite.socket, "socket", Quiet):
            invite._sweep("192.168.7.20", 20001, lambda: True)
        self.assertEqual(len(asked), 254)
        self.assertTrue(all(where.startswith("192.168.7.") for where in asked))


if __name__ == "__main__":
    unittest.main()
