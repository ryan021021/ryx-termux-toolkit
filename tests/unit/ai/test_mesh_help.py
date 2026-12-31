"""Um aparelho pensa pelo outro (ADR-0021): vez, queda, mentira e permissão, sem rede."""

from __future__ import annotations

import json
import logging
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ryx.ai import mesh_help
from ryx.ai.providers import ProviderError
from ryx.core.locks import exclusive
from ryx.network import access, mesh_tasks, pairing, wire
from ryx.network.errors import LinkError, MeshError, RefusedError
from ryx.work.scheduler import Facts
from tests.helpers import make_ctx, write
from tests.unit.network.test_mesh import fake_identity, key_line

LOGGER = logging.getLogger("ryx-test")
STRONG = Facts("server", False, 16000, 90000, None, True)
WEAK = Facts("personal", True, 900, 4000, 30, False)
ASK = [{"role": "user", "content": "oi"}]


class HelpCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx, _ = make_ctx(self.root / "celular")
        self.paths = self.ctx.paths
        self.me = fake_identity(self.paths)
        self.pc, self.pc_paths = self.join("pc")
        self.old, self.old_paths = self.join("velho")
        self.now = time.time()
        self.handlers = mesh_help.handlers(self.paths, self.clock, self.tick)

    def clock(self):
        return self.now

    def tick(self, seconds):
        self.now += seconds

    def join(self, name, grant=True):
        ctx, _ = make_ctx(self.root / name)
        identity = fake_identity(ctx.paths)
        plan = pairing.plan_pair(
            self.paths, identity.node_id, name, identity.key.line, identity.key.fingerprint
        )
        pairing.apply_pair(self.paths, self.paths.home, plan, "cmd")
        if grant:
            mesh_tasks.grant(self.paths, identity.node_id, mesh_tasks.HELP)
        endpoint = pairing.make_endpoint("127.0.0.1", 22, "user", key_line())
        back = pairing.plan_pair(
            ctx.paths, self.me.node_id, "celular", self.me.key.line, self.me.key.fingerprint,
            endpoint,
        )  # fmt: skip
        pairing.apply_pair(ctx.paths, ctx.paths.home, back, None, calls_only=True)
        return identity.node_id, ctx.paths

    def take(self, peer, facts=STRONG, wait=0, models=("modelo",)):
        body = {"models": list(models), "facts": facts.as_dict(), "wait": wait}
        return self.handlers["take"](peer, None, body)["ask"]

    def done(self, peer, key, text="resposta", ok=True):
        body = {"key": key, "ok": ok, "text": text, "model": "modelo"}
        return self.handlers["done"](peer, None, body)["kept"]

    def ask(self, script, timeout=60, messages=ASK):
        """Pergunta de verdade; `script` roda a cada espera, como se fosse a rede."""

        def sleep(seconds):
            self.tick(seconds)
            script()

        return mesh_help.ask(self.paths, messages, 100, "regras", timeout, self.clock, sleep)

    def waiting(self):
        return mesh_help._all(self.paths)


class AskTest(HelpCase):
    def test_a_melhor_maquina_tem_a_vez_e_a_resposta_diz_quem_foi(self):
        self.take(self.old, WEAK)
        self.take(self.pc, STRONG)
        self.assertEqual([x.name for x in mesh_help.helpers(self.paths, self.clock)],
                         ["pc", "velho"])  # fmt: skip
        order = []

        def script():
            for name, peer, facts in (("velho", self.old, WEAK), ("pc", self.pc, STRONG)):
                found = self.take(peer, facts)
                if found:
                    order.append(name)
                    self.assertEqual((found["system"], found["messages"]), ("regras", ASK))
                    self.assertTrue(self.done(peer, found["key"], f"sou o {name}"))

        reply, who = self.ask(script)
        self.assertEqual((reply.text, who, order), ("sou o pc", "pc (modelo)", ["pc"]))
        self.assertEqual(self.waiting(), [])

    def test_sem_a_melhor_vale_quem_chegar(self):
        self.take(self.old, WEAK)
        self.take(self.pc, STRONG)
        start = self.now

        def script():
            found = self.take(self.old, WEAK)
            if found:
                self.done(self.old, found["key"], "eu respondo")

        self.assertEqual(self.ask(script)[0].text, "eu respondo")
        self.assertGreaterEqual(self.now - start, mesh_help.FIRST_TURN_S - 1)

    def test_ninguem_ajudando_ou_presenca_velha_falha_na_hora(self):
        for wait in (None, mesh_help.SEEN_S + 1):
            if wait:
                self.take(self.pc)
                self.tick(wait)
            with self.assertRaisesRegex(ProviderError, "nenhum aparelho seu está ajudando"):
                self.ask(self.fail)

    def test_quem_sumiu_no_meio_perde_a_vez_para_o_outro(self):
        self.take(self.old, WEAK)
        self.take(self.pc, STRONG)
        taken = []

        def script():
            if not taken:
                taken.append(self.take(self.pc, STRONG))  # pega e cai, sem dar mais sinal
            found = self.take(self.old, WEAK)
            if found:
                self.done(self.old, found["key"], "terminei por ele")

        self.assertEqual(self.ask(script, timeout=300)[0].text, "terminei por ele")
        self.assertFalse(self.done(self.pc, taken[0]["key"], "voltei tarde"))

    def test_todos_falharam_avisa_antes_do_prazo(self):
        self.take(self.pc)
        start = self.now

        def script():
            found = self.take(self.pc)
            if found:
                self.done(self.pc, found["key"], "", ok=False)

        with self.assertRaisesRegex(ProviderError, "não conseguiram responder"):
            self.ask(script, timeout=600)
        self.assertLess(self.now - start, 30)
        self.assertEqual(self.waiting(), [])

    def test_prazo_vence_e_nao_deixa_pergunta_para_tras(self):
        self.take(self.pc)

        def script():
            self.take(self.pc)

        with self.assertRaisesRegex(ProviderError, "a tempo"):
            self.ask(script, timeout=10)
        self.assertEqual(self.waiting(), [])

    def test_fila_cheia_e_fila_travada(self):
        self.take(self.pc)
        for number in range(mesh_help.MAX_WAITING):
            key = f"{number:032x}"
            item = {"version": 1, "key": key, "state": "WAITING", "created": int(self.now),
                    "expires": int(self.now) + 999, "first": self.pc, "open_at": 0, "lease": 0,
                    "helper": None, "tried": [], "ask": {}}  # fmt: skip
            mesh_help._put(self.paths, item)
        with self.assertRaisesRegex(ProviderError, "perguntas demais"):
            self.ask(self.fail)
        self.tick(1000)
        self.take(self.pc, models=("m",))
        with (
            mock.patch.object(mesh_help, "LOCK_WAIT_S", 0.05),
            exclusive(mesh_help._root(self.paths) / "fila.lock"),
            self.assertRaisesRegex(ProviderError, "ocupada"),
        ):
            self.ask(self.fail)

    def test_conversa_grande_perde_o_comeco_e_a_pergunta_fica(self):
        self.take(self.pc)
        long = [{"role": "user", "content": f"{n} " + "ç" * 3000} for n in range(20)]
        seen = []

        def script():
            found = self.take(self.pc)
            if found:
                seen.append(found["messages"])
                self.done(self.pc, found["key"])

        self.ask(script, messages=[*long, *ASK])
        self.assertEqual(seen[0][-1], ASK[0])
        self.assertLess(len(json.dumps(seen[0])), mesh_help.MAX_ASK_BYTES)
        with self.assertRaisesRegex(ProviderError, "não cabe"):
            self.ask(self.fail, messages=[{"role": "user", "content": "ç" * 20_000}])

    def test_arquivo_estragado_na_fila_e_na_presenca_nao_derruba(self):
        self.take(self.pc)
        write(mesh_help._root(self.paths) / f"{'a' * 32}.json", "{")
        write(mesh_help._root(self.paths) / f"{'b' * 32}.json", "[]")
        self.assertIsNone(self.take(self.pc))
        write(mesh_help._helpers_path(self.paths), "x")
        self.assertEqual(mesh_help.helpers(self.paths, self.clock), [])
        self.take(self.pc)
        self.assertEqual(len(mesh_help.helpers(self.paths, self.clock)), 1)


class PermissionTest(HelpCase):
    def test_sem_liberacao_nao_ve_pergunta_nem_vira_ajudante(self):
        stranger, _ = self.join("curioso", grant=False)
        for name, body in (
            ("take", {"models": ["m"], "facts": {}, "wait": 0}),
            ("done", {"key": "a" * 32, "ok": True, "text": "x", "model": "m"}),
        ):
            with self.assertRaisesRegex(MeshError, "não liberou"):
                self.handlers[name](stranger, None, body)
        self.assertEqual(mesh_help.helpers(self.paths, self.clock), [])

    def test_tirar_a_liberacao_vale_para_quem_ja_espera(self):
        self.take(self.pc)

        def tick(seconds):
            self.tick(seconds)
            mesh_tasks.deny(self.paths, self.pc, mesh_tasks.HELP)

        handlers = mesh_help.handlers(self.paths, self.clock, tick)
        with self.assertRaisesRegex(MeshError, "não liberou"):
            handlers["take"](self.pc, None, {"models": ["m"], "facts": {}, "wait": 20})
        self.assertEqual(mesh_help.helpers(self.paths, self.clock), [])

    def test_ajudar_nao_da_o_direito_de_mandar_tarefa(self):
        peer = pairing.load_peers(self.paths)[self.pc]
        self.assertEqual(
            [kind for kind in mesh_tasks.granted(self.pc, peer) if kind != mesh_tasks.HELP], []
        )

    def test_um_ajudante_nao_responde_a_pergunta_do_outro(self):
        self.take(self.old, WEAK)
        self.take(self.pc, STRONG)
        cheated = []

        def script():
            found = self.take(self.pc, STRONG)
            if found:
                cheated.append(self.done(self.old, found["key"], "mentira"))
                self.done(self.pc, found["key"], "verdade")

        self.assertEqual(self.ask(script)[0].text, "verdade")
        self.assertEqual(cheated, [False])

    def test_mensagem_torta_e_recusada(self):
        good = {"key": "a" * 32, "ok": True, "text": "x", "model": "m"}
        for change in ({"key": "../x"}, {"key": 1}, {"ok": "sim"}, {"text": None},
                       {"text": "x" * 30_000}, {"model": 3}):  # fmt: skip
            with self.subTest(str(change)[:30]), self.assertRaises(MeshError):
                self.handlers["done"](self.pc, None, {**good, **change})
        for wait in (-1, 999, "1", True, None):
            with self.subTest(wait), self.assertRaises(MeshError):
                self.handlers["take"](self.pc, None, {"models": [], "facts": {}, "wait": wait})
        self.assertIsNone(self.take(self.pc, models=(1, "", "\n")))
        self.assertEqual(mesh_help.helpers(self.paths, self.clock), [])


class HelperTest(HelpCase):
    """O lado de quem ajuda, falando com o de quem pergunta por um cabo falso."""

    def wire(self, paths, peer_id, kind, body=None, **_extra):
        self.assertEqual(peer_id, self.me.node_id)
        try:
            return {"ok": True, "result": self.handlers[kind](self.pc, None, body)}
        except MeshError as exc:
            return {"ok": False, "error": str(exc)}

    def help(self, think, wire=None):
        return mesh_help.help_once(
            self.pc_paths, self.me.node_id, ["modelo"], STRONG, think, wire or self.wire, 0
        )

    def test_ida_e_volta(self):
        self.assertIsNone(self.help(self.fail))
        said = []

        def script():
            said.append(self.help(lambda messages, _top, _system: f"li {messages[0]['content']}"))

        self.assertEqual(self.ask(script)[0].text, "li oi")
        self.assertIn("respondi em", said[-1])

    def test_modelo_que_quebra_devolve_a_vez(self):
        self.help(self.fail)

        def broken(*_args):
            raise RuntimeError("sem memória")

        said = []
        with self.assertRaisesRegex(ProviderError, "não conseguiram"):
            self.ask(lambda: said.append(self.help(broken)))
        self.assertIn("não consegui (RuntimeError)", said[0])

    def test_recusa_e_pergunta_torta(self):
        mesh_tasks.deny(self.paths, self.pc, mesh_tasks.HELP)
        with self.assertRaises(RefusedError):
            self.help(self.fail)
        good = {"key": "a" * 32, "system": "", "messages": ASK, "max_tokens": 5}
        for change in ({"messages": []}, {"messages": [{"role": "system", "content": "x"}]},
                       {"max_tokens": 10**9}, {"key": "x"}, {"system": 1}):  # fmt: skip
            answer = {"ok": True, "result": {"ask": {**good, **change}}}
            with self.subTest(change), self.assertRaisesRegex(MeshError, "inválido"):
                self.help(self.fail, lambda *_a, _one=answer, **_k: _one)

    def test_resposta_enorme_e_cortada_para_caber(self):
        self.assertLessEqual(len(json.dumps(mesh_help._short("ç" * 90_000))),
                             mesh_help.MAX_TEXT_BYTES)  # fmt: skip

    def test_sem_rede_descansa_cada_vez_mais_e_volta(self):
        rests, said, stop = [], [], threading.Event()

        class Clock:
            is_set = staticmethod(stop.is_set)

            @staticmethod
            def wait(seconds):
                if seconds != 0.5:  # 0.5 é só o laço que espera as linhas
                    rests.append(seconds)
                    if len(rests) == 3:
                        stop.set()
                    return stop.is_set()
                return stop.wait(0.05)

        def cut(*_args, **_kwargs):
            raise LinkError("sem rota")

        mesh_help.serve(
            self.pc_paths, [self.me.node_id], lambda: ["m"], lambda: STRONG, lambda: None,
            self.fail, LOGGER, said.append, Clock(), cut,
        )  # fmt: skip
        self.assertTrue(rests[0] < rests[1] < rests[2], rests)
        self.assertIn("sem rota", said[0])


class CallOnlyTest(HelpCase):
    def test_par_so_para_chamar_nao_entra_aqui(self):
        peer = pairing.load_peers(self.pc_paths)[self.me.node_id]
        self.assertTrue(peer["calls_only"])
        self.assertFalse(access.receives(peer))
        keys = access.authorized_keys_path(self.pc_paths.home)
        self.assertNotIn("ssh-ed25519", keys.read_text() if keys.exists() else "")
        message = json.dumps({"v": 1, "id": "a" * 32, "ts": int(time.time()), "type": "status"})
        reply = wire.handle_rpc(self.pc_paths, self.me.node_id, message.encode(), "1")
        self.assertFalse(reply["ok"])
        self.assertIn("não autorizado", reply["error"])

    def test_so_para_chamar_precisa_de_endereco(self):
        ctx, _ = make_ctx(self.root / "novo")
        fake_identity(ctx.paths)
        key = self.me.key
        plan = pairing.plan_pair(ctx.paths, self.me.node_id, "x", key.line, key.fingerprint)
        with self.assertRaisesRegex(MeshError, "precisa de endereço"):
            pairing.apply_pair(ctx.paths, ctx.paths.home, plan, None, calls_only=True)


if __name__ == "__main__":
    unittest.main()
