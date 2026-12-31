"""Vários celulares (ADR-0027): cartão adulterado, par sem permissão, resposta hostil e quedas."""

from __future__ import annotations

import argparse
import json
import random
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ryx.core.outcome import OK, WARN, UserError
from ryx.core.platform import PlatformInfo
from ryx.host import phones, services
from ryx.modules import node as cli
from ryx.modules import server
from ryx.network import access, fleet, mesh_tasks, pairing, wire
from ryx.network.errors import LinkError, MeshError
from tests.helpers import make_ctx
from tests.unit.network.test_mesh import fake_identity, key_line


class FakeUnit:
    installed = True

    def __init__(self):
        self.done, self.broken = [], False
        self.state = {"dufs": services.RUNNING, "sshd": services.RUNNING, "guarda": "RUNNING"}

    def names(self):
        return list(self.state)

    def managed(self, name):
        return name != "sshd"

    def info(self, name):
        return services.ServiceInfo(name, self.state[name], True, 1, 1, self.managed(name), "")

    def list(self):
        return [self.info(name) for name in self.state]

    def act(self, name, action):
        if self.broken:
            raise UserError("dufs não ficou de pé")
        self.done.append((name, action))
        self.state[name] = services.STOPPED if action == "stop" else services.RUNNING
        return self.info(name)


class FleetCase(unittest.TestCase):
    """Dois aparelhos de verdade no disco; só o cabo entre eles é de mentira."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.here, self.lines = make_ctx(root / "aqui")
        self.there, _ = make_ctx(root / "la")
        self.me, self.other = fake_identity(self.here.paths), fake_identity(self.there.paths)
        self.pair(self.here.paths, self.other, "la")
        self.pair(self.there.paths, self.me, "aqui")
        self.unit = FakeUnit()

    def pair(self, paths, other, name):
        where = pairing.make_endpoint("127.0.0.1", 8022, "u0_a1", key_line())
        plan = pairing.plan_pair(
            paths, other.node_id, name, other.key.line, other.key.fingerprint, where
        )
        pairing.apply_pair(paths, paths.home, plan, "cmd")

    def grant(self):
        mesh_tasks.grant(self.there.paths, self.me.node_id, mesh_tasks.SERVICES)

    def call(self, _paths, _peer, kind, body=None):
        handlers = fleet.handlers(self.there.paths, lambda: self.unit)
        handlers["capabilities"] = lambda *_: {"version": "0.1", "facts": {"battery_percent": 80}}
        raw = json.dumps(wire.new_message(kind, body=body)).encode()
        return wire.handle_rpc(self.there.paths, self.me.node_id, raw, "0.1", handlers=handlers)


class ServicesTest(FleetCase):
    def order(self, name, action="restart"):
        return fleet.order(self.here.paths, self.other.node_id, name, action, self.call)

    def test_sem_liberacao_ve_as_medidas_mas_nao_os_servicos(self):
        found = fleet.look(self.here.paths, self.call)[0]
        self.assertEqual((found["online"], found["services"]), (True, None))
        self.assertEqual(found["facts"], {"battery_percent": 80})
        self.assertIn("não liberados", found["detail"])
        with self.assertRaisesRegex(MeshError, "não liberados"):
            self.order("dufs")
        self.assertEqual(self.unit.done, [])

    def test_liberado_comanda_so_o_que_o_ryx_criou(self):
        self.grant()
        rows = {row["name"]: row for row in fleet.look(self.here.paths, self.call)[0]["services"]}
        self.assertEqual(
            [rows[x]["mine"] for x in ("dufs", "sshd", "guarda")], [True, False, False]
        )
        self.assertEqual(self.order("dufs", "stop"), services.STOPPED)
        for name in ("sshd", "guarda", "nada", "../x", "", "dufs\n"):
            with self.subTest(name), self.assertRaisesRegex(MeshError, "não pode ser comandado"):
                self.order(name)
        for bad in ("enable", "remove", "create", None, 1, ["stop"]):
            with self.subTest(bad), self.assertRaises(MeshError):
                self.order("dufs", bad)
        self.assertEqual(self.unit.done, [("dufs", "stop")])

    def test_tirar_a_liberacao_ou_revogar_vale_na_hora(self):
        self.grant()
        self.order("dufs")
        mesh_tasks.deny(self.there.paths, self.me.node_id, mesh_tasks.SERVICES)
        with self.assertRaises(MeshError):
            self.order("dufs")
        self.grant()
        mesh_tasks.revoke(self.there.paths, self.there.paths.home, self.me.node_id, "cmd")
        with self.assertRaises(MeshError):
            self.order("dufs")
        self.assertEqual(len(self.unit.done), 1)

    def test_servico_que_nao_sobe_vira_recusa_com_motivo(self):
        self.grant()
        self.unit.broken = True
        with self.assertRaisesRegex(MeshError, "não ficou de pé"):
            self.order("dufs")

    def test_comando_so_com_as_duas_confirmacoes(self):
        args = argparse.Namespace(
            action="service", peer_id=self.other.node_id, order="stop", name="dufs",
            apply=True, yes=False,
        )  # fmt: skip
        with mock.patch.object(fleet, "order", return_value="STOPPED") as order:
            cli.run(args, self.here)
            order.assert_not_called()
            args.yes = True
            cli.run(args, self.here)
            order.assert_called_once()


class LookTest(FleetCase):
    def test_um_fora_do_ar_nao_atrasa_nem_derruba_os_outros(self):
        for number in range(4):
            ctx, _ = make_ctx(self.here.paths.home.parent / f"n{number}")
            self.pair(self.here.paths, fake_identity(ctx.paths), f"n{number}")
        barrier = threading.Barrier(5, timeout=10)  # só passa se os cinco forem chamados juntos

        def call(paths, peer, kind, body=None):
            if kind == "capabilities":
                barrier.wait()
            if peer != self.other.node_id:
                raise LinkError("sem resposta")
            return self.call(paths, peer, kind, body)

        found = fleet.look(self.here.paths, call)
        self.assertEqual(sum(item["online"] for item in found), 1)
        for item in found:
            if not item["online"]:
                self.assertEqual((item["facts"], item["services"]), ({}, None))

    def test_resposta_hostil_nunca_derruba_nem_passa_texto_cru(self):
        chance = random.Random(27)  # noqa: S311
        junk = [None, 1, "x\x1b[2J", [], {}, True, ["a"], {"services": 3}, "é" * 9000, -1.5]
        for turn in range(2000):
            service = {k: chance.choice(junk) for k in ("name", "state", "enabled", "mine")}
            body = {
                "ok": chance.choice([True, False, None, "sim"]),
                "result": chance.choice([
                    *junk,
                    {"version": chance.choice(junk), "facts": {"\x1b": chance.choice(junk)}},
                    {"services": [service] * chance.choice([1, 500])},
                ]),
                "error": chance.choice(junk),
            }  # fmt: skip
            with self.subTest(turn):
                found = fleet.look(self.here.paths, lambda *_a, _b=body, **_k: _b)[0]
                text = json.dumps(found, ensure_ascii=False)
                self.assertNotIn("\x1b", text)
                self.assertNotIn("\\u001b", text)
                self.assertLessEqual(len(found["services"] or []), fleet.MAX_SERVICES)
                self.assertLess(len(text), 20_000)


class CardTest(FleetCase):
    def setUp(self):
        super().setUp()
        self.fields = {
            "id": "ab" * 8, "name": "motorola-g54", "key": key_line(), "host": "192.0.2.7",
            "port": 8022, "user": "u0_a9", "hostkey": key_line(),
        }  # fmt: skip
        self.card = fleet.make_card(self.fields)

    def join(self, card, check, apply=True):
        args = argparse.Namespace(
            action="join", card=card, check=check, name=None, call_only=False,
            accept_revoked_key=False, apply=apply, yes=apply,
        )  # fmt: skip
        with mock.patch.object(access, "forced_command", return_value="cmd"):
            return cli.run(args, self.here)

    def test_vai_e_volta_mesmo_com_a_linha_quebrada(self):
        broken = f" {self.card[:50]}\n{self.card[50:]} \n"
        self.assertEqual(fleet.read_card(broken), {**self.fields, "card": self.card})
        self.assertTrue(fleet.same_code(self.card, fleet.check_code(self.card).upper()))

    def test_pareia_e_a_simulacao_nao_grava(self):
        check = fleet.check_code(self.card)
        self.join(self.card, check, apply=False)
        self.assertNotIn(self.fields["id"], pairing.load_peers(self.here.paths))
        self.join(self.card, check)
        peer = pairing.load_peers(self.here.paths)[self.fields["id"]]
        self.assertEqual((peer["name"], peer["endpoint"]["port"]), ("motorola-g54", 8022))

    def test_trocar_qualquer_campo_no_caminho_e_recusado(self):
        check = fleet.check_code(self.card)
        swaps = {"id": "cd" * 8, "name": "outro", "key": key_line(), "host": "192.0.2.8",
                 "port": 22, "user": "root", "hostkey": key_line()}  # fmt: skip
        for field, value in swaps.items():
            forged = fleet.make_card({**self.fields, field: value})
            with self.subTest(field), self.assertRaisesRegex(UserError, "não bate"):
                self.join(forged, check)
        for typed in ("", "aaaa", check[:-1], check + "a"):
            with self.subTest(typed), self.assertRaisesRegex(UserError, "não bate"):
                self.join(self.card, typed)
        self.assertNotIn(self.fields["id"], pairing.load_peers(self.here.paths))

    def test_campo_ruim_com_conferencia_certa_ainda_e_recusado(self):
        for field, value in {
            "id": "x", "name": "A B", "key": "ssh-rsa AAAA", "host": "-oProxyCommand=x",
            "port": 0, "user": "a b", "hostkey": "",
        }.items():  # fmt: skip
            card = fleet.make_card({**self.fields, field: value})
            with self.subTest(field), self.assertRaises(UserError):
                self.join(card, fleet.check_code(card))

    def test_lixo_vira_recusa_e_nunca_outro_erro(self):
        chance = random.Random(5)  # noqa: S311
        for turn in range(3000):
            text = list(self.card)
            for _ in range(chance.randint(1, 6)):
                text[chance.randrange(len(text))] = chr(chance.randrange(1, 300))
            forged = "".join(text)[: chance.randint(1, len(text))]
            with self.subTest(turn):
                try:
                    found = fleet.read_card(forged)
                except MeshError:
                    continue
                self.assertFalse(
                    fleet.same_code(found["card"], fleet.check_code(self.card))
                    and found["card"] != self.card
                )


class PhoneTest(unittest.TestCase):
    def look(self, sdk=36, env=None, **props):
        base = {"ro.product.brand": "Xiaomi", "ro.product.model": "23053RN02A",
                "ro.product.cpu.abi": "arm64-v8a"}  # fmt: skip
        base |= {key.replace("_", "."): value for key, value in props.items()}
        info = PlatformInfo("Linux", "aarch64", "3.13", True, "/p", "16", "bash", sdk, "0.118")
        return phones.look(info, env or {}, lambda command: base.get(command[1]))

    def test_marca_com_dica_e_marca_desconhecida(self):
        for brand in phones.VENDOR_TIPS:
            self.assertGreater(len(phones.tip(brand.upper())), len(phones.ANY_TIP))
        for brand in (None, "", "marca-nova"):
            self.assertEqual(phones.tip(brand), phones.ANY_TIP)

    def test_apelido_sempre_serve_no_mesh(self):
        self.assertEqual(phones.slug(self.look()), "xiaomi-23053rn02a")
        for model in ("é ç", "x" * 90, "---", "\x1b[2J", "a" * 24 + " - b"):
            name = phones.slug(self.look(ro_product_model=model))
            with self.subTest(model):
                self.assertRegex(name, pairing.NAME_RE)

    def test_o_que_derruba_o_servidor_aparece(self):
        def status(phone, children=5):
            return {check.name: check.status for check in phones.checks(phone, children)}

        good = status(self.look(env={"TERMUX_APK_RELEASE": "F_DROID"}))
        self.assertEqual((good["origem do Termux"], good["processos filhos"]), (OK, OK))
        self.assertEqual(good["bateria"], WARN)  # não dá para medir: nunca vira certo
        play = status(self.look(env={"TERMUX_APK_RELEASE": "GOOGLE_PLAY_STORE"}), 30)
        self.assertEqual((play["origem do Termux"], play["processos filhos"]), (WARN, WARN))
        old = status(self.look(sdk=23, ro_product_cpu_abi="armeabi-v7a"))
        self.assertEqual((old["versão do Android"], old["processador"]), (WARN, WARN))
        self.assertNotIn("processos filhos", old)

    def test_celular_que_nao_diz_nada_fica_como_nao_medido(self):
        info = PlatformInfo("Linux", "aarch64", "3.13", True, "/p", None, None)
        found = phones.look(info, {}, lambda _command: None)
        self.assertEqual((found.brand, found.model, found.chip, found.source), (None,) * 4)
        self.assertEqual(phones.slug(found), "celular")
        phones.checks(found, 0)

    def test_fora_do_termux_recusa(self):
        ctx, _ = make_ctx(Path(tempfile.gettempdir()) / f"ryx-{time.time_ns()}")
        with self.assertRaisesRegex(UserError, "Termux"):
            server._phone(ctx, argparse.Namespace())


if __name__ == "__main__":
    unittest.main()
