"""Escolha e entrega com três nós: A (quem pede), B e C, ligados por um cabo falso."""

from __future__ import annotations

import argparse
import dataclasses
import json
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from ryx.core.locks import exclusive
from ryx.core.outcome import UserError
from ryx.modules import scheduler as cli
from ryx.modules import tasks as tasks_cli
from ryx.network import dispatch, mesh_tasks, pairing, ssh, wire
from ryx.network.errors import MeshError
from ryx.network.meshstore import save_peers
from ryx.work import scheduler, taskqueue
from ryx.work.kinds import KINDS, MAX_TEXT_BYTES, TaskError
from ryx.work.scheduler import Facts
from tests.helpers import make_ctx, write
from tests.unit.network.test_mesh import NOW, fake_identity, key_line

KIND = "validate-config"
GOOD_TEXT = '[core]\nlog_level = "info"\n'
PC = Facts("worker", False, 4000, 9000)
PHONE = Facts("personal", True, 900, 9000, 80, False, 30.0)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx, self.lines = make_ctx(self.root / "a")
        self.a = self.ctx.paths
        self.me = fake_identity(self.a, "a" * 16)
        write(self.a.config_dir / "config.toml", GOOD_TEXT)
        self.now = NOW
        self.facts = {"a": PHONE, "b": PC, "c": replace(PC, profile="dedicated")}
        self.cut: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []
        self.peers = {name: self.add_peer(name, port) for name, port in (("b", 1), ("c", 2))}
        self.node = dispatch.Node(self.a, True, "personal", self.measure("a"))

    def clock(self):
        return self.now

    def measure(self, name):
        return lambda open_tasks: replace(self.facts[name], open_tasks=open_tasks)

    def add_peer(self, name, port):
        paths = make_ctx(self.root / name)[0].paths
        identity = fake_identity(paths, name * 16)
        mine, other = self.me.key, identity.key
        plan = pairing.plan_pair(paths, self.me.node_id, "a", mine.line, mine.fingerprint)
        pairing.apply_pair(paths, paths.home, plan, "cmd")
        mesh_tasks.grant(paths, self.me.node_id, KIND)
        endpoint = pairing.make_endpoint("127.0.0.1", port, "user", key_line())
        plan = pairing.plan_pair(
            self.a, identity.node_id, name, other.line, other.fingerprint, endpoint
        )
        pairing.apply_pair(self.a, self.a.home, plan, "cmd")
        return paths

    def runner(self, argv, input=None, timeout=None):  # noqa: A002
        name = {"1": "b", "2": "c"}[argv[argv.index("-p") + 1]]
        kind = json.loads(input)["type"]
        self.calls.append((name, kind))
        cut = self.cut.get(name)
        if cut == "tudo" or (cut == "submit" and kind == "submit"):
            return subprocess.CompletedProcess(argv, 255, "", "Connection refused")
        handlers = mesh_tasks.handlers(self.peers[name], "0.1.0", False, measure=self.measure(name))
        reply = wire.handle_rpc(
            self.peers[name], self.me.node_id, input.encode(), "0.1.0", self.clock, handlers
        )
        if cut == "volta" and kind == "submit":
            return subprocess.CompletedProcess(argv, 255, "", "Connection reset")
        return subprocess.CompletedProcess(argv, 0, json.dumps(reply), "")

    def caller(self, paths, peer_id, kind, now, body=None):
        return ssh.call(paths, peer_id, kind, self.runner, now, body)

    def survey(self, share=True, kind=KIND):
        return dispatch.survey(self.node, kind, share, self.clock, self.caller)

    def place(self, share=True, **kwargs):
        ranked = scheduler.rank(self.survey(share))
        body = {"text": GOOD_TEXT}
        return dispatch.place(
            self.node, KIND, body, ranked, now=self.clock, caller=self.caller, **kwargs
        )

    def why(self, share=True):
        return {c.name: scheduler.explain(c) for c in self.survey(share)}

    def tasks(self, name):
        return mesh_tasks.open_queue(self.peers[name]).list_tasks()


class EscolhaTest(Base):
    def test_poupa_o_celular_e_vai_para_o_dedicado(self):
        outcome = self.place()
        self.assertEqual((outcome.chosen.name, outcome.record["state"]), ("c", "SUCCEEDED"))
        self.assertEqual(outcome.record["result"], {"valid": True, "errors": 0, "first_error": ""})
        self.assertEqual((len(self.tasks("c")), self.tasks("b")), (1, []))

    def test_sem_share_nenhum_par_e_consultado(self):
        outcome = self.place(share=False)
        self.assertTrue(outcome.local)
        self.assertEqual(outcome.record["state"], "SUCCEEDED")
        self.assertEqual(self.calls, [])
        self.assertIn("--share", self.why(share=False)["b"])

    def test_no_sem_liberacao_revogado_ou_sem_endereco_sai(self):
        mesh_tasks.deny(self.peers["c"], self.me.node_id, KIND)
        self.assertIn("não liberou", self.why()["c"])
        pairing.revoke(self.a, self.a.home, "c" * 16, "cmd")
        self.assertNotIn("c", self.why())
        peers = pairing.load_peers(self.a)
        del peers["b" * 16]["endpoint"]
        save_peers(self.a, peers)
        self.assertIn("sem endereço", self.why()["b"])
        self.assertTrue(self.place().local)

    def test_no_incompativel_sai_pelo_que_anunciou(self):
        needs = scheduler.Requirements(scheduler.LIGHT, capabilities=("nao.existe",))
        kind = replace(KINDS[KIND], needs=needs)
        with mock.patch.dict(KINDS, {KIND: kind}):
            self.assertEqual(scheduler.rank(self.survey()), [])

    def test_no_fora_do_ar_nao_e_chamado_de_novo_logo_em_seguida(self):
        self.cut["c"] = "tudo"
        self.assertIn("Connection refused", self.why()["c"])
        self.calls.clear()
        self.assertIn("não respondeu há pouco", self.why()["c"])
        self.assertNotIn("c", [name for name, _ in self.calls])
        self.now += mesh_tasks.PRESENCE_TTL_S + 1
        self.cut.clear()
        self.assertIn("serve", self.why()["c"])

    def test_resposta_estranha_do_par_nao_vira_elegivel(self):
        def reply(result):
            return lambda *_a, **_k: {"ok": True, "result": result}

        good = {"task_kinds": [KIND], "capabilities": {}, "facts": PC.as_dict()}
        cases = [None, [], {}, {**good, "facts": None}, {**good, "task_kinds": KIND}]
        for result in cases:
            with self.subTest(result=result):
                found = dispatch.survey(self.node, KIND, True, self.clock, reply(result))
                self.assertEqual([c.name for c in found if c.ok], ["este nó"])
        found = dispatch.survey(self.node, KIND, True, self.clock, reply(good))
        self.assertEqual(len([c for c in found if c.ok]), 3)

    def test_tarefa_presa_ao_aparelho_nao_e_agendada(self):
        self.assertEqual(dispatch.portable_kinds(), [KIND])
        with self.assertRaisesRegex(MeshError, "depende do aparelho"):
            self.survey(kind="checksum")


class EntregaTest(Base):
    def test_par_que_cai_depois_da_escolha_passa_para_o_proximo(self):
        self.cut["c"] = "submit"
        outcome = self.place()
        self.assertEqual((outcome.chosen.name, outcome.record["state"]), ("b", "SUCCEEDED"))
        self.assertEqual(len(outcome.skipped), 1)
        self.assertEqual([i["peer"] for i in mesh_tasks.load_outbox(self.a)], ["b" * 16])

    def test_todos_caem_e_roda_aqui_sem_deixar_pendencia(self):
        self.cut = {"b": "submit", "c": "volta"}
        outcome = self.place()
        self.assertTrue(outcome.local)
        self.assertEqual(outcome.record["state"], "SUCCEEDED")
        item = mesh_tasks.load_outbox(self.a)[0]
        self.assertEqual((item["state"], item["error"]), ("CANCELLED", "feita neste nó"))
        self.assertEqual(mesh_tasks.sync(self.a, self.clock, self.caller), [])

    def test_sem_este_no_fica_pendente_e_o_sync_entrega(self):
        self.facts["a"] = replace(PHONE, battery_percent=5)
        self.cut = {"b": "submit", "c": "submit"}
        outcome = self.place(priority="high")
        self.assertEqual((outcome.chosen.name, outcome.record["state"]), ("b", "PENDING"))
        self.assertEqual(outcome.record["priority"], 1)
        self.cut.clear()
        done = mesh_tasks.sync(self.a, self.clock, self.caller)
        self.assertEqual([i["state"] for i in done], ["SUCCEEDED"])

    def test_quem_recebe_confere_de_novo(self):
        ranked = scheduler.rank(self.survey())
        self.facts["c"] = replace(PHONE, battery_percent=3)  # mudou depois do anúncio
        outcome = dispatch.place(
            self.node, KIND, {"text": "x"}, ranked, now=self.clock, caller=self.caller
        )
        self.assertEqual(outcome.chosen.name, "b")
        self.assertIn("bateria em 3%", outcome.skipped[0])
        self.assertEqual(self.tasks("c"), [])

    def test_par_hostil_nao_derruba_o_agendador(self):
        good, values = self.runner, ["null", "NaN", "1e999", "9" * 4000, '"\\ud800"', "[[1]]", "{}"]
        fields = [field.name for field in dataclasses.fields(Facts)]
        facts = [f'"facts": {{"{f}": {v}}}' for f in fields for v in values]
        whole = [f'"{f}": {v}' for f in ("facts", "capabilities", "task_kinds") for v in values]
        bodies = [f'{{"task_kinds": ["{KIND}"], {part}}}' for part in facts + whole]
        cases = [(f'{{"v": 1, "id": "ID", "ok": true, "result": {b}}}').encode() for b in bodies]
        cases += [b"\xff", b"[" * 12000 + b"]" * 12000, b"x" * 70000]
        for raw in cases:

            def runner(argv, input=None, timeout=None, raw=raw):  # noqa: A002
                if argv[argv.index("-p") + 1] != "2":
                    return good(argv, input, timeout)
                sent = json.loads(input)["id"].encode()
                return subprocess.CompletedProcess(argv, 0, raw.replace(b"ID", sent), b"")

            self.now += 200  # a presença anterior venceu: os dois são consultados
            with self.subTest(raw=raw[:120]), mock.patch.object(self, "runner", runner):
                names = [c.name for c in scheduler.rank(self.survey()) if c.verdict.ok]
                self.assertIn("b", names)

    def test_no_maximo_tres_tentativas(self):
        ranked = scheduler.rank(self.survey())
        self.cut = {"b": "submit", "c": "submit"}
        with mock.patch.object(dispatch, "MAX_PLACEMENTS", 1):
            outcome = dispatch.place(
                self.node, KIND, {"text": "x"}, ranked, now=self.clock, caller=self.caller
            )
        self.assertEqual((outcome.chosen.name, outcome.record["state"]), ("c", "PENDING"))

    def test_fila_local_ocupada_e_erro_claro(self):
        lock = exclusive(self.a.state_dir / taskqueue.LOCK_NAME)
        with lock, self.assertRaisesRegex(MeshError, "nenhum nó aceitou"):
            self.place(share=False)

    def after_submit(self, action):
        """Outro processo age entre a entrada da tarefa na fila deste nó e a execução dela."""
        real = taskqueue.TaskQueue.run_one

        def run_one(queue, task_id):
            action(queue, task_id)
            return real(queue, task_id)

        return mock.patch.object(taskqueue.TaskQueue, "run_one", run_one)

    def test_trava_presa_depois_de_enfileirar_nao_manda_a_tarefa_tambem_a_um_par(self):
        lock = exclusive(self.a.state_dir / taskqueue.LOCK_NAME)
        self.addCleanup(lock.__exit__, None, None, None)
        ranked = sorted(scheduler.rank(self.survey()), key=lambda c: not c.local)
        with (
            self.after_submit(lambda *_: lock.__enter__()),
            mock.patch.object(taskqueue, "CLAIM_WAIT_S", 0.0),
        ):
            outcome = dispatch.place(
                self.node, KIND, {"text": "x"}, ranked, now=self.clock, caller=self.caller
            )
        (task,) = mesh_tasks.open_queue(self.a).list_tasks()
        self.assertEqual((outcome.local, outcome.record["id"]), (True, task["id"]))
        self.assertEqual(outcome.record["state"], "QUEUED")
        self.assertEqual((self.tasks("b"), self.tasks("c")), ([], []))

    def test_outro_processo_pega_a_tarefa_e_isso_nao_e_erro(self):
        with self.after_submit(lambda queue, task_id: queue._claim(task_id)):
            outcome = self.place(share=False)
        self.assertEqual((outcome.local, outcome.record["state"]), (True, "RUNNING"))

    def test_tarefa_cancelada_antes_de_rodar_continua_sendo_erro(self):
        with (
            self.after_submit(lambda queue, task_id: queue.cancel(task_id)),
            self.assertRaisesRegex(MeshError, "CANCELLED"),
        ):
            self.place(share=False)


class ValidateConfigTest(Base):
    def run_text(self, text):
        kind = KINDS[KIND]
        return kind.execute(self.root, kind.check_args({"text": text}))

    def test_resultados(self):
        self.assertTrue(self.run_text(GOOD_TEXT)["valid"])
        bad = self.run_text('[core]\nlog_level = "x"\nnada = 1\n')
        self.assertEqual((bad["valid"], bad["errors"]), (False, 2))
        self.assertIn("TOML inválido", self.run_text("[")["first_error"])
        self.assertFalse(self.run_text("a = " + "[" * 5000)["valid"])

    def test_entrada_recusada(self):
        kind = KINDS[KIND]
        for args in ({}, {"text": 3}, {"text": "a" * 9000}, {"text": "é" * 2000}):
            with self.subTest(args=str(args)[:20]), self.assertRaises(TaskError):
                kind.check_args(args)
        write(self.a.config_dir / "grande", "a" * 9000)
        (self.a.config_dir / "bin").write_bytes(b"\xff\xfe")
        write(self.a.state_dir / "segredo", "x")
        for path in ("../state/segredo", "/etc/passwd", "nada", "grande", "bin"):
            with self.subTest(path=path), self.assertRaises(TaskError):
                kind.from_path(self.a.config_dir, path)
        try:
            (self.a.config_dir / "atalho").symlink_to(self.a.state_dir / "segredo")
        except OSError:
            return
        with self.assertRaises(TaskError):
            kind.from_path(self.a.config_dir, "atalho")

    def test_o_maior_texto_cabe_no_pedido(self):
        text = "é" * ((MAX_TEXT_BYTES - 2) // 6)
        args = KINDS[KIND].check_args({"text": text})
        mesh_tasks._check_submit({"key": "0" * 32, "kind": KIND, "args": args})

    def test_conteudo_nao_aparece_na_listagem(self):
        args = argparse.Namespace(action="submit", kind=KIND, path="config.toml", apply=True)
        args.yes = False
        tasks_cli.run(args, self.ctx)
        task = mesh_tasks.open_queue(self.a).list_tasks()[0]
        tasks_cli.run(argparse.Namespace(action="show", id=task["id"]), self.ctx)
        self.assertNotIn("log_level", "\n".join(self.lines))


class CliTest(Base):
    def run_cli(self, action, **values):
        base = {"kind": KIND, "share": False, "json": False, "path": "config.toml"}
        base |= {"priority": "normal", "apply": False, "yes": False, **values}
        survey, place = dispatch.survey, dispatch.place

        def fake_place(node, kind, body, ranked, priority):
            return place(node, kind, body, ranked, priority, self.clock, self.caller)

        with (
            mock.patch.object(cli, "_node", lambda _ctx: self.node),
            mock.patch.object(
                dispatch, "survey", lambda n, k, s: survey(n, k, s, self.clock, self.caller)
            ),
            mock.patch.object(dispatch, "place", fake_place),
        ):
            return cli.run(argparse.Namespace(action=action, **base), self.ctx)

    def test_facts_e_explain(self):
        self.run_cli("facts")
        self.assertIn("battery_percent: 80", self.lines)
        self.facts["a"] = Facts("personal", True)
        self.run_cli("facts")
        self.assertIn("battery_percent: não medido", self.lines)
        self.lines.clear()
        self.assertEqual(self.run_cli("explain", share=True), 0)
        self.assertTrue(self.lines[0].startswith("1. c "))
        self.lines.clear()
        self.run_cli("explain", json=True)
        data = json.loads("\n".join(self.lines))
        self.assertEqual(data["order"], ["a" * 16])
        self.assertEqual(data["nodes"][1]["refusals"][0]["code"], "dado")

    def test_simulacao_nao_roda(self):
        self.run_cli("run", share=True)
        self.assertIn("[simulação]", self.lines[-1])
        self.assertEqual((self.tasks("b"), self.tasks("c")), ([], []))
        self.assertEqual(mesh_tasks.load_outbox(self.a), [])

    def test_run(self):
        self.assertEqual(self.run_cli("run", share=True, apply=True), 0)
        self.assertIn("SUCCEEDED em c", self.lines[0])
        self.assertIn("valid: True", self.lines)

    def test_ninguem_serve(self):
        self.facts["a"] = replace(PHONE, battery_percent=5)
        with self.assertRaisesRegex(UserError, "mais tarde"):
            self.run_cli("run", apply=True)
        self.assertEqual(self.run_cli("explain"), 1)


if __name__ == "__main__":
    unittest.main()
