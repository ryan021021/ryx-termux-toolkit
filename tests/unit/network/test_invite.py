"""Entrada na rede por código (ADR-0033): dois lados de verdade em 127.0.0.1, e quem tenta furar."""

from __future__ import annotations

import errno
import json
import socket
import threading
import time
import unittest
from unittest import mock

from ryx.core.paths import mesh_files
from ryx.host import device
from ryx.network import access, fleet, invite, joining, mesh_tasks, pairing, ssh, wire
from ryx.network.errors import LinkError, MeshError, RefusedError
from tests.helpers import make_ctx
from tests.unit.network.test_fleet import FleetCase
from tests.unit.network.test_mesh import fake_identity, key_line

HOME = "127.0.0.1"


def card(name="celular", host="192.168.0.7", **over):
    fields = {"id": "a" * 16, "name": name, "key": key_line(), "host": host, "port": 8022,
              "user": "u0_a1", "hostkey": key_line()}  # fmt: skip
    return fleet.make_card({**fields, **over})


class CodeTest(unittest.TestCase):
    def test_ida_e_volta_mesmo_mal_digitado(self):
        secret = bytes(range(8))
        code = invite.make_code("192.168.0.12", 40123, secret)
        self.assertRegex(code, r"^([0-9A-HJKMNP-TV-Z]{4}-){5}[0-9A-HJKMNP-TV-Z]{4}$")
        for typed in (code, code.lower(), code.replace("-", " "), code.replace("0", "o"),
                      code.replace("1", "l")):  # fmt: skip
            self.assertEqual(invite.read_code(typed), ("192.168.0.12", 40123, secret))

    def test_letra_trocada_e_pega_quase_sempre(self):
        code = invite.make_code("10.0.0.3", 40123, b"12345678")
        passed = 0
        for at, char in enumerate(code):
            for other in invite.ALPHABET:
                if char == "-" or other == char:
                    continue
                try:
                    invite.read_code(code[:at] + other + code[at + 1 :])
                    passed += 1
                except MeshError:
                    pass
        self.assertLess(passed, 24 * 31 * 0.02)  # 1 em 256; o segredo errado cai na conversa

    def test_codigo_para_fora_da_rede_nao_conecta(self):
        for host in ("8.8.8.8", "127.0.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255"):  # noqa: S104
            with self.subTest(host), self.assertRaisesRegex(MeshError, "fora da sua rede"):
                invite.read_code(invite.make_code(host, 40123, b"12345678"))
        with self.assertRaises(MeshError):
            invite.read_code(invite.make_code("10.0.0.1", 80, b"12345678"))
        for host in ("100.64.1.2", "172.16.0.9", "10.1.2.3"):
            self.assertEqual(invite.read_code(invite.make_code(host, 4000, b"12345678"))[0], host)
        for bad in ("", "x", "A" * 23, "A" * 25, "ç" * 24, "U" * 24, "0" * 2000):
            with self.subTest(bad[:5]), self.assertRaises(MeshError):
                invite.read_code(bad)


class TalkTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(invite, "POLL_S", 0.02))
        self.got, self.mine = [], []

    def open(self, **more):
        found = invite.Invite(card("casa"), HOME, self.got.append, **more)
        self.addCleanup(found.close)
        return found

    def enter(self, code, mine=None):
        out = {}

        def work():
            try:
                out["ok"] = invite.enter(code, mine or card(), self.mine.append, loopback=True,
                                         window_s=8)  # fmt: skip
            except MeshError as exc:
                out["no"] = str(exc)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        return thread, out

    def until(self, check):
        end = time.monotonic() + 8
        while not check():
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)

    def raw(self, host, data):
        """Fala direto com a porta, como quem está na rede e não viu a tela."""
        where = invite.read_code(host.code or "", loopback=True)[:2]
        with socket.create_connection(where, timeout=5) as sock:
            sock.sendall(data)
            try:
                sock.shutdown(socket.SHUT_WR)
            except OSError as exc:  # no macOS, o outro lado já ter fechado vira ENOTCONN aqui
                if exc.errno != errno.ENOTCONN:
                    raise
            back = b""
            while chunk := sock.recv(4096):
                back += chunk
        return back

    def test_so_depois_do_sim_os_dois_se_registram(self):
        host = self.open()
        thread, out = self.enter(host.code)
        self.until(lambda: host.state == invite.ASKED)
        time.sleep(0.1)
        self.assertEqual((self.got, self.mine, out), ([], [], {}))
        self.assertIsNone(host.view()["code"])
        host.answer(True)
        thread.join(8)
        self.assertEqual(out["ok"]["name"], "casa")
        self.assertEqual([item["name"] for item in self.got], ["celular"])
        self.assertEqual([item["name"] for item in self.mine], ["casa"])
        with self.assertRaises(MeshError):
            host.answer(True)

    def test_fechar_logo_depois_da_resposta_espera_o_outro_ouvir(self):
        """Prova no A15 (31/12/2026): o terminal saía com o sim e o outro ficava sem resposta."""
        for allow, expected in ((True, "ok"), (False, "no")):
            with self.subTest(allow):
                host = self.open()
                thread, out = self.enter(host.code)
                self.until(lambda host=host: host.state == invite.ASKED)
                host.answer(allow)
                host.close(5)
                thread.join(8)
                self.assertIn(expected, out)
                self.assertNotIn("fechou", out.get("no", ""))

    def test_nao_e_nao(self):
        host = self.open()
        thread, out = self.enter(host.code)
        self.until(lambda: host.state == invite.ASKED)
        host.answer(False)
        thread.join(8)
        self.assertIn("disse não", out["no"])
        self.assertEqual((self.got, self.mine), ([], []))

    def test_segundo_aparelho_com_o_mesmo_codigo_fica_de_fora(self):
        host = self.open()
        first, _ = self.enter(host.code)
        self.until(lambda: host.state == invite.ASKED)
        second, out = self.enter(host.code, card("outro", id="b" * 16))
        second.join(8)
        self.assertIn("já usou esse código", out["no"])
        host.answer(True)
        first.join(8)
        self.assertEqual([item["name"] for item in self.got], ["celular"])

    def test_sem_o_segredo_nao_entra_nem_troca_o_cartao(self):
        host = self.open()
        where, port, secret = invite.read_code(host.code, loopback=True)
        thread, out = self.enter(invite.make_code(where, port, b"errado!!"))
        thread.join(8)
        self.assertIn("não aceitou esse código", out["no"])
        nonce, good = "0" * 32, card()
        seal = invite._seal(secret, "pedido", nonce, good)
        changed = {"card": card("invasor"), "nonce": nonce, "mac": seal}
        back = json.loads(self.raw(host, json.dumps(changed).encode() + b"\n"))
        self.assertEqual(back, {"state": "WRONG"})
        self.assertEqual((host.state, self.got), (invite.WAITING, []))

    def test_lixo_na_porta_nao_derruba_nem_abre(self):
        host = self.open()
        with mock.patch.object(invite, "WAIT_S", 0.3):
            half = b'{"card":"\\ud800","nonce":"' + b"0" * 32 + b'","mac":"a"}\n'
            for data in (b"", b"\n", b"{}\n", b"[]\n", b"GET / HTTP/1.1\r\n\r\n", b"x" * 9000,
                         b'{"card":1,"nonce":2,"mac":3}\n', b"[" * 5000 + b"\n", b"\xff\xfe\n",
                         half, half.replace(b'"a"', b'"\\ud800"')):  # fmt: skip
                with self.subTest(data[:20]):
                    try:
                        self.assertNotIn(b"ryx1.", self.raw(host, data))
                    except ConnectionError:
                        pass  # fechou na cara: também serve
        thread, out = self.enter(host.code)
        self.until(lambda: host.state == invite.ASKED)
        host.answer(True)
        thread.join(8)
        self.assertIn("ok", out)

    def test_muita_tentativa_errada_fecha_o_convite(self):
        host = self.open()
        with mock.patch.object(invite, "MAX_WRONG", 3):
            for _ in range(3):
                self.raw(host, b"{}\n")
            self.until(lambda: host.state == invite.CLOSED)
        self.assertIn("Muitas tentativas", host.view()["detail"])

    def test_vence_e_fecha_a_porta(self):
        host = self.open(window_s=0.2)
        code = host.code
        self.until(lambda: host.state == invite.CLOSED)
        thread, out = self.enter(code)
        thread.join(8)
        self.assertIn("não achei o outro aparelho", out["no"])

    def test_resposta_de_um_impostor_e_recusada(self):
        """Alguém no caminho responde no lugar do dono, sem saber o segredo."""
        fake = socket.create_server((HOME, 0))
        self.addCleanup(fake.close)

        def answer():
            sock, _ = fake.accept()
            with sock:
                sock.recv(8192)
                reply = {"state": "ACCEPTED", "card": card("impostor"), "mac": "0" * 64}
                sock.sendall(json.dumps(reply).encode() + b"\n")

        threading.Thread(target=answer, daemon=True).start()
        thread, out = self.enter(invite.make_code(HOME, fake.getsockname()[1], b"12345678"))
        thread.join(8)
        self.assertIn("não veio do aparelho", out["no"])
        self.assertEqual(self.mine, [])

    def test_cartao_que_nao_serve_volta_como_recusa_e_o_codigo_continua(self):
        def refuse(found):
            if found["name"] == "ruim":
                raise MeshError("essa chave já pertence a outro")

        host = self.open(check=refuse)
        thread, out = self.enter(host.code, card("ruim"))
        thread.join(8)
        self.assertIn("motivo está na tela dele", out["no"])
        self.assertEqual((host.state, host.view()["detail"]),
                         (invite.WAITING, "essa chave já pertence a outro"))  # fmt: skip


class JoiningTest(unittest.TestCase):
    """Os dois aparelhos inteiros no disco; só o SSH entre eles é de mentira."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.here, _ = make_ctx(Path(tmp.name) / "aqui")
        self.there, _ = make_ctx(Path(tmp.name) / "la")
        self.me, self.other = fake_identity(self.here.paths), fake_identity(self.there.paths)
        self.enterContext(mock.patch.object(invite, "POLL_S", 0.02))
        self.enterContext(mock.patch.object(access, "forced_command", lambda *_a: "cmd"))
        self.enterContext(mock.patch.object(joining, "own_card", self.card))
        self.ping = self.enterContext(
            mock.patch.object(mesh_tasks, "contact", return_value={"ok": True})
        )
        self.calls_only = False
        self.host = joining.Joining(self.here, loopback=True)
        self.guest = joining.Joining(self.there, loopback=True)
        self.addCleanup(self.host.close)

    def card(self, ctx, _host):
        mine = ctx is self.here
        who = self.me if mine else self.other
        over = {"id": who.node_id, "key": who.key.line}
        if self.calls_only and not mine:
            over |= {"host": "", "port": 0, "user": "", "hostkey": ""}
        return card("casa" if mine else "novo", **over)

    def wait(self, side, *states):
        end = time.monotonic() + 8
        while (now := side.state())["state"] not in states:
            self.assertLess(time.monotonic(), end, now)
            time.sleep(0.01)
        return now

    def join(self):
        code = self.host.show(HOME)["code"]
        self.guest.enter(code)
        now = self.wait(self.host, invite.ASKED)
        self.host.answer("yes")
        done = (joining.JOINED, joining.FAILED)
        return now, self.wait(self.host, *done), self.wait(self.guest, *done)

    def test_um_sim_registra_os_dois_sem_permissao(self):
        asked, host, guest = self.join()
        self.assertEqual((asked["name"], asked["returning"]), ("novo", False))
        self.assertEqual((host["state"], host["detail"]), (joining.JOINED, ""))
        self.assertEqual((guest["state"], guest["name"]), (joining.JOINED, "casa"))
        for ctx, who in ((self.here, self.other), (self.there, self.me)):
            peer = pairing.load_peers(ctx.paths)[who.node_id]
            self.assertEqual(peer["state"], "AUTHORIZED")
            self.assertEqual(mesh_tasks.granted(who.node_id, peer), [])
            self.assertFalse(mesh_tasks.may_help(who.node_id, peer))
            self.assertIn(
                "restrict,command=", access.authorized_keys_path(ctx.paths.home).read_text()
            )

    def test_quem_so_chama_nao_ganha_visita(self):
        self.calls_only = True
        _, host, guest = self.join()
        self.assertEqual((host["detail"], guest["detail"]), ("", ""))
        self.assertNotIn("endpoint", pairing.load_peers(self.here.paths)[self.other.node_id])
        self.assertTrue(pairing.load_peers(self.there.paths)[self.me.node_id]["calls_only"])
        self.assertFalse(access.authorized_keys_path(self.there.paths.home).exists())

    def test_quem_ja_saiu_volta_avisado_e_sem_as_permissoes_velhas(self):
        self.join()
        mesh_tasks.grant(self.here.paths, self.other.node_id, mesh_tasks.SERVICES)
        mesh_tasks.revoke(self.here.paths, self.here.paths.home, self.other.node_id, "cmd")
        asked, host, _ = self.join()
        self.assertTrue(asked["returning"])
        self.assertEqual(host["state"], joining.JOINED)
        peer = pairing.load_peers(self.here.paths)[self.other.node_id]
        self.assertEqual(mesh_tasks.granted(self.other.node_id, peer), [])

    def test_juntou_mas_nao_responde_conta_a_verdade(self):
        self.ping.side_effect = LinkError("porta fechada")
        with mock.patch.object(joining, "TEST_S", 0):
            _, host, guest = self.join()
        for now in (host, guest):
            self.assertEqual(now["state"], joining.JOINED)
            self.assertIn("ainda não respondeu: porta fechada", now["detail"])

    def test_quem_nao_busca_a_resposta_aparece_no_aviso(self):
        code = self.host.show(HOME)["code"]
        self.guest.enter(code)
        self.wait(self.host, invite.ASKED)
        self.guest._stop.set()
        time.sleep(0.2)
        with mock.patch.object(joining, "HEARD_S", 0.2):
            self.host.answer("yes")
            now = self.wait(self.host, joining.JOINED)
        self.assertIn("não voltou para buscar", now["detail"])
        self.host._invite.heard.set()

    def test_dois_do_mesmo_modelo_ganham_nomes_diferentes(self):
        third = fake_identity(make_ctx(self.here.paths.home / "x")[0].paths)
        plan = pairing.plan_pair(
            self.here.paths, third.node_id, "novo", third.key.line, third.key.fingerprint
        )
        pairing.apply_pair(self.here.paths, self.here.paths.home, plan, "cmd")
        self.join()
        self.assertEqual(pairing.load_peers(self.here.paths)[self.other.node_id]["name"], "novo-2")

    def test_sem_wifi_e_resposta_fora_de_hora(self):
        for found in ((None, False), ("100.70.0.1", True), ("8.8.8.8", False)):
            side = joining.Joining(self.here)
            with (
                self.subTest(found),
                mock.patch.object(device, "network", return_value=found),
                self.assertRaises(MeshError),
            ):
                side.show()
        with self.assertRaises(MeshError):
            self.host.answer("yes")
        self.host.show(HOME)
        for word in ("yes", "no", "talvez"):
            with self.subTest(word), self.assertRaises(MeshError):
                self.host.answer(word)
        self.assertEqual(self.host.answer("close")["state"], invite.CLOSED)


class LeaveTest(FleetCase):
    def test_quem_sai_so_tira_a_si_mesmo(self):
        self.assertTrue(self.call(None, None, "leave")["ok"])
        peers = pairing.load_peers(self.there.paths)
        self.assertEqual(peers[self.me.node_id]["state"], "REVOKED")
        self.assertFalse(self.call(None, None, "leave")["ok"])
        self.assertNotIn("leave", wire.READ_TYPES)

    def test_aviso_vai_depois_do_corte_e_com_a_chave_fixada(self):
        seen = {}

        def run(argv, input, timeout):  # noqa: A002 — nome do subprocess
            known = next(arg for arg in argv if arg.startswith("UserKnownHostsFile="))
            seen["known"] = known
            message = json.loads(input)
            seen["type"] = message["type"]
            seen["state"] = pairing.load_peers(self.here.paths)[self.other.node_id]["state"]
            reply = json.dumps({"v": 1, "id": message["id"], "ok": True, "result": {}})
            return mock.Mock(stdout=reply, stderr="", returncode=0)

        tell = ssh.farewell(self.here.paths, self.other.node_id, run)
        mesh_tasks.revoke(self.here.paths, self.here.paths.home, self.other.node_id, "cmd")
        self.assertTrue(tell())
        self.assertEqual((seen["type"], seen["state"]), ("leave", "REVOKED"))
        self.assertNotIn(str(mesh_files(self.here.paths).known_hosts), seen["known"])
        self.assertFalse(ssh.farewell(self.here.paths, self.other.node_id, run)())
        self.assertFalse(ssh.farewell(self.here.paths, "0" * 16, run)())

    def test_par_fora_do_ar_nao_impede_a_saida(self):
        def run(*_args, **_more):
            raise OSError("sem rede")

        self.assertFalse(ssh.farewell(self.here.paths, self.other.node_id, run)())

    def moved(self, **body):
        return self.call(None, None, "moved", body)

    def test_so_troca_o_proprio_endereco_e_a_chave_fica(self):
        before = dict(pairing.load_peers(self.there.paths)[self.me.node_id]["endpoint"])
        self.assertTrue(self.moved(host="192.168.0.99", port=8022)["ok"])
        after = pairing.load_peers(self.there.paths)[self.me.node_id]["endpoint"]
        self.assertEqual(after, {**before, "host": "192.168.0.99"})
        for host, port in (("8.8.8.8", 22), ("casa.lan", 22), ("127.0.0.1", 22), (None, 22),
                           ("192.168.0.9", "22"), ("192.168.0.9", True), ("192.168.0.9", 0),
                           ("-oProxyCommand=x", 22)):  # fmt: skip
            with self.subTest(host=host, port=port):
                self.assertFalse(self.moved(host=host, port=port)["ok"])
        self.assertEqual(pairing.load_peers(self.there.paths)[self.me.node_id]["endpoint"], after)

    def test_avisa_uma_vez_e_insiste_com_quem_estava_desligado(self):
        calls, down = [], [True]

        def caller(_paths, peer_id, kind, body):
            calls.append((kind, body["host"]))
            if down[0]:
                raise LinkError("desligado")
            return {"ok": True}

        def go(host, now):
            return fleet.announce(self.here.paths, host, 8022, now, caller)

        self.assertEqual(go("192.168.0.5", 1000), 0)
        self.assertEqual(go("192.168.0.5", 1300), 0)
        self.assertEqual(len(calls), 1)  # não insiste a cada volta da guarda
        down[0] = False
        self.assertEqual(go("192.168.0.5", 1000 + fleet.ANNOUNCE_S + 1), 1)
        self.assertEqual(go("192.168.0.5", 90000), 0)
        self.assertEqual(go("192.168.0.6", 90001), 1)
        self.assertEqual(calls[-1], ("moved", "192.168.0.6"))
        for host in (None, "8.8.8.8"):
            self.assertEqual(go(host, 200000), 0)

    def test_versao_antiga_que_recusa_nao_e_chamada_de_novo(self):
        calls = []

        def caller(*_args, **_more):
            calls.append(1)
            raise RefusedError("tipo de mensagem não permitido")

        for now in (1000, 99999):
            fleet.announce(self.here.paths, "192.168.0.5", 8022, now, caller)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
