"""Tarefa remota, permissão por par, presença e fila de saída, com dois nós num cabo falso."""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from ryx.core.locks import exclusive
from ryx.core.outcome import UserError
from ryx.core.paths import mesh_files
from ryx.host import backup
from ryx.modules import node, tasks
from ryx.network import mesh_tasks, pairing, ssh, wire
from ryx.network.errors import LinkError, MeshBusy, MeshError
from ryx.network.identity import parse_public_key
from ryx.work import taskqueue
from ryx.work.kinds import KINDS, Kind, TaskError
from ryx.work.scheduler import HEAVY, Facts, Requirements
from tests.helpers import make_ctx, write
from tests.unit.network.test_mesh import NOW, fake_identity, key_line

CONTENT = "[core]\nx = 1\n"
SHA = hashlib.sha256(CONTENT.encode()).hexdigest()
ARGS = {"path": "config.toml"}
GOOD = Facts("worker", False, 4000, 9000)


class Base(unittest.TestCase):
    """A chama, B recebe.

    `self.cut` corta o cabo: "ida" (B nem vê) ou "volta" (B roda, mas A não fica sabendo).
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.ctx_a, self.lines = make_ctx(root / "a")
        self.ctx_b, self.lines_b = make_ctx(root / "b")
        self.a, self.b = self.ctx_a.paths, self.ctx_b.paths
        self.id_a, self.id_b = fake_identity(self.a), fake_identity(self.b)
        self.pair_b_accepts_a()
        endpoint = pairing.make_endpoint("127.0.0.1", 22, "user", key_line())
        key = self.id_b.key
        plan = pairing.plan_pair(
            self.a, self.id_b.node_id, "b", key.line, key.fingerprint, endpoint
        )
        pairing.apply_pair(self.a, self.a.home, plan, "cmd")
        write(self.b.config_dir / "config.toml", CONTENT)
        self.now = NOW
        self.facts = GOOD
        self.cut: str | None = None
        self.delivered = 0
        self.executions = 0
        real = KINDS["checksum"]

        def execute(base, args):
            self.executions += 1
            return real.execute(base, args)

        self.kind = replace(real, execute=execute)
        patcher = mock.patch.dict(KINDS, {"checksum": self.kind})
        patcher.start()
        self.addCleanup(patcher.stop)

    def pair_b_accepts_a(self):
        key = self.id_a.key
        plan = pairing.plan_pair(self.b, self.id_a.node_id, "a", key.line, key.fingerprint)
        pairing.apply_pair(self.b, self.b.home, plan, "cmd")

    def clock(self):
        return self.now

    def runner(self, argv, input=None, timeout=None):  # noqa: A002
        if self.cut == "ida":
            return subprocess.CompletedProcess(argv, 255, "", "Connection refused")
        self.delivered += 1
        reply = self.receive(input.encode())
        if self.cut == "volta":
            return subprocess.CompletedProcess(argv, 255, "", "Connection reset")
        return subprocess.CompletedProcess(argv, 0, json.dumps(reply), "")

    def measure(self, open_tasks):
        return replace(self.facts, open_tasks=open_tasks)

    def receive(self, raw: bytes):
        handlers = mesh_tasks.handlers(self.b, "0.1.0", False, measure=self.measure)
        return wire.handle_rpc(self.b, self.id_a.node_id, raw, "0.1.0", self.clock, handlers)

    def caller(self, paths, peer_id, kind, now, body=None):
        return ssh.call(paths, peer_id, kind, self.runner, now, body)

    def grant(self):
        mesh_tasks.grant(self.b, self.id_a.node_id, "checksum")

    def enqueue(self, args=ARGS):
        return mesh_tasks.enqueue(self.a, self.id_b.node_id, "checksum", args, self.clock)

    def deliver(self, key):
        return mesh_tasks.deliver(self.a, key, self.clock, self.caller)

    def sync(self):
        return mesh_tasks.sync(self.a, self.clock, self.caller)

    def submit_raw(self, **changes):
        body = {"key": secrets.token_hex(16), "kind": "checksum", "args": ARGS, **changes}
        return self.receive(json.dumps(wire.new_message("submit", self.clock, body)).encode())

    def queue_b(self):
        return mesh_tasks.open_queue(self.b)


class PermissaoTest(Base):
    def test_sem_liberacao_nada_roda_nem_fica_registrado(self):
        item, _ = self.deliver(self.enqueue())
        self.assertEqual(item["state"], "FAILED")
        self.assertIn("não liberada", item["error"])
        self.assertEqual((self.executions, self.queue_b().list_tasks()), (0, []))

    def test_liberar_e_tirar(self):
        self.grant()
        self.assertTrue(self.submit_raw()["ok"])
        mesh_tasks.deny(self.b, self.id_a.node_id, "checksum")
        self.assertIn("não liberada", self.submit_raw()["error"])
        with self.assertRaisesRegex(MeshError, "não está liberado"):
            mesh_tasks.deny(self.b, self.id_a.node_id, "checksum")

    def test_revogar_ou_parear_de_novo_apaga_a_liberacao(self):
        self.grant()
        self.pair_b_accepts_a()
        self.assertFalse(self.submit_raw()["ok"])
        self.grant()
        pairing.revoke(self.b, self.b.home, self.id_a.node_id, "cmd")
        self.assertNotIn("grants", pairing.load_peers(self.b)[self.id_a.node_id])
        self.assertEqual(self.submit_raw()["error"], "par não autorizado")

    def test_liberacao_e_presa_ao_par_a_chave_e_ao_protocolo(self):
        self.grant()
        peers = pairing.load_peers(self.b)
        peer = peers[self.id_a.node_id]
        self.assertEqual(mesh_tasks.granted(self.id_a.node_id, peer), ["checksum"])
        self.assertEqual(mesh_tasks.granted("0" * 16, peer), [])
        self.assertEqual(
            mesh_tasks.granted(self.id_a.node_id, {**peer, "key": key_line()}),
            [],
        )
        with mock.patch.object(mesh_tasks, "MESH_VERSION", 2):
            self.assertEqual(mesh_tasks.granted(self.id_a.node_id, peer), [])
        for broken in (None, [], {"checksum": True}, {"checksum": "x"}):
            with self.subTest(broken=broken):
                bad = {**peer, "grants": broken}
                self.assertEqual(mesh_tasks.granted(self.id_a.node_id, bad), [])

    def test_tipo_com_efeito_nunca_e_remoto(self):
        effect = Kind("apagar", 1, 60, dict, lambda _r, _a: {})
        with mock.patch.dict(KINDS, {"apagar": effect}):
            with self.assertRaises(MeshError):
                mesh_tasks.grant(self.b, self.id_a.node_id, "apagar")
            with self.assertRaisesRegex(TaskError, "tem efeito"):
                self.queue_b().submit_remote("p", "k", "apagar", {})

    def test_liberar_par_desconhecido(self):
        with self.assertRaises(MeshError):
            mesh_tasks.grant(self.b, "0" * 16, "checksum")


class RecebeTest(Base):
    def setUp(self):
        super().setUp()
        self.grant()

    def test_corpo_invalido_e_recusado_sem_executar(self):
        cases = {
            "chave": {"key": "abc"},
            "tipo": {"kind": 3},
            "args lista": {"args": []},
            "args grande": {"args": {"path": "a" * 11000}},
            "campo a mais": {"extra": 1},
            "caminho fora": {"args": {"path": "../state/mesh/id_ed25519"}},
            "absoluto": {"args": {"path": "/etc/passwd"}},
            "surrogate": {"args": {"path": "\ud800"}},
            "terminal": {"args": {"path": "x\x1b]0;PWN\x07\x1b[2J\nlinha falsa"}},
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                reply = self.submit_raw(**change)
                refused = not reply["ok"] or reply["result"]["state"] == "FAILED"
                self.assertTrue(refused, reply)
        self.assertEqual(self.executions, 0)

    def test_ping_com_body_e_submit_sem_body_sao_recusados(self):
        ping = wire.new_message("ping", self.clock, {"x": 1})
        self.assertIn("não leva body", self.receive(json.dumps(ping).encode())["error"])
        bare = wire.new_message("submit", self.clock)
        self.assertIn("precisa ter exatamente", self.receive(json.dumps(bare).encode())["error"])

    def test_link_simbolico_nao_escapa_da_pasta_de_config(self):
        secret = write(self.b.state_dir / "segredo", "x")
        try:
            (self.b.config_dir / "atalho").symlink_to(secret)
        except OSError:
            self.skipTest("sem permissão para criar link simbólico")
        reply = self.submit_raw(args={"path": "atalho"})
        self.assertEqual(reply["result"]["state"], "FAILED")
        self.assertIn("fora da raiz", reply["result"]["error"])

    def test_mesma_chave_nao_roda_de_novo_e_outro_pedido_e_recusado(self):
        key = secrets.token_hex(16)
        first, second = self.submit_raw(key=key), self.submit_raw(key=key)
        self.assertEqual(first["result"], second["result"])
        self.assertEqual(first["result"]["result"]["sha256"], SHA)
        self.assertEqual(self.executions, 1)
        other = self.submit_raw(key=key, args={"path": "outro.toml"})
        self.assertIn("já usada", other["error"])

    def test_fila_ocupada_pede_para_repetir(self):
        with exclusive(self.b.state_dir / taskqueue.LOCK_NAME):
            reply = self.submit_raw()
        self.assertEqual((reply["ok"], reply["retry"]), (False, True))
        self.assertNotIn("retry", self.submit_raw(kind="outro"))

    def test_limite_por_par_vale_na_fila_mesmo_sem_o_do_perfil(self):
        queue = self.queue_b()
        for _ in range(taskqueue.REMOTE_ACTIVE):
            queue.submit_remote("p" * 16, secrets.token_hex(16), "checksum", ARGS)
        with self.assertRaisesRegex(taskqueue.TaskBusy, "para este par"):
            queue.submit_remote("p" * 16, secrets.token_hex(16), "checksum", ARGS)
        queue.submit_remote("q" * 16, secrets.token_hex(16), "checksum", ARGS)

    def test_limite_de_abertas_por_par(self):
        queue = self.queue_b()
        for index in range(taskqueue.REMOTE_ACTIVE):
            queue.submit_remote(self.id_a.node_id, str(index), "checksum", ARGS)
        self.assertIs(self.submit_raw()["retry"], True)
        queue.submit_remote("outro", "k", "checksum", ARGS)  # o limite de um par não é do outro

    def test_historico_remoto_e_limitado_e_nao_apaga_tarefa_local(self):
        local = self.queue_b().submit("checksum", ARGS)
        with mock.patch.object(taskqueue, "REMOTE_HISTORY", 3):
            keys = [secrets.token_hex(16) for _ in range(6)]
            for key in keys:
                self.assertTrue(self.submit_raw(key=key)["ok"])
        tasks = self.queue_b().list_tasks()
        kept = {t["origin"]["key"] for t in tasks if t.get("origin")}
        self.assertEqual(kept, set(keys[-3:]))
        self.assertIn(local["id"], [t["id"] for t in tasks])

    def test_execucao_que_morreu_no_meio_e_retomada_so_com_lease_vencido(self):
        moment = [datetime(2027, 1, 1, tzinfo=UTC)]
        queue = taskqueue.TaskQueue(
            self.b.state_dir / taskqueue.QUEUE_FILE, self.b.config_dir, "morto", lambda: moment[0]
        )
        key = secrets.token_hex(16)
        task = queue.submit_remote(self.id_a.node_id, key, "checksum", ARGS)
        queue._claim(task["id"])
        with mock.patch.object(mesh_tasks, "open_queue", lambda _p: queue):
            self.assertEqual(self.submit_raw(key=key)["result"]["state"], "RUNNING")
            self.assertEqual(self.executions, 0)
            moment[0] += timedelta(seconds=61)
            self.assertEqual(self.submit_raw(key=key)["result"]["state"], "SUCCEEDED")
        self.assertEqual(self.executions, 1)

    def test_fila_corrompida_e_disco_cheio_viram_resposta(self):
        path = write(self.b.state_dir / taskqueue.QUEUE_FILE, "{")
        reply = self.submit_raw()
        self.assertEqual(reply["error"], "fila deste nó ilegível")
        path.unlink()
        with mock.patch.object(taskqueue, "save_state", side_effect=OSError(28, "sem espaço")):
            reply = self.submit_raw()
        self.assertEqual((reply["ok"], reply["retry"]), (False, True))
        self.assertIn("sem espaço", reply["error"])

    def test_capacidades_sem_evidencia(self):
        message = json.dumps(wire.new_message("capabilities", self.clock)).encode()
        result = self.receive(message)["result"]
        self.assertEqual(result["task_kinds"], ["checksum"])
        self.assertEqual(result["capabilities"]["runtime.python"], "SUPPORTED")
        self.assertEqual(
            set(result), {"version", "protocol", "capabilities", "task_kinds", "facts"}
        )

    def test_aparelho_sem_folga_recusa_e_diz_se_adianta_repetir(self):
        phone = Facts("personal", True, 900, 9000, 20, False, 30.0)
        self.facts = phone
        reply = self.submit_raw()
        self.assertEqual((reply["ok"], reply["retry"]), (False, True))
        self.assertIn("bateria em 20%", reply["error"])
        self.assertEqual(self.queue_b().list_tasks(), [])
        self.facts = replace(phone, charging=True)
        self.assertTrue(self.submit_raw()["ok"])
        # Perfil pessoal nega tarefa pesada (M7): repetir não adianta.
        heavy = replace(self.kind, needs=Requirements(HEAVY))
        with mock.patch.dict(KINDS, {"checksum": heavy}):
            reply = self.submit_raw()
        self.assertIn("não aceita tarefa pesada", reply["error"])
        self.assertNotIn("retry", reply)
        self.assertEqual(self.executions, 1)

    def test_tarefa_gravada_no_formato_antigo_ainda_reconhece_a_chave(self):
        key = secrets.token_hex(16)
        self.submit_raw(key=key)
        path = self.b.state_dir / taskqueue.QUEUE_FILE
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["tasks"][0]["origin"]["digest"]
        data["tasks"][0]["origin"]["args"] = ARGS
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertTrue(self.submit_raw(key=key)["ok"])
        self.assertFalse(self.submit_raw(key=key, args={"path": "outro"})["ok"])
        self.assertEqual(self.executions, 1)

    def test_resultado_pronto_sai_mesmo_com_o_aparelho_sem_folga(self):
        key = secrets.token_hex(16)
        self.submit_raw(key=key)
        self.facts = Facts("personal", True, 1, 1, 1, False, 90.0)
        self.assertEqual(self.submit_raw(key=key)["result"]["state"], "SUCCEEDED")
        self.assertFalse(self.submit_raw()["ok"])

    def test_no_sem_atendentes_recusa_submit(self):
        body = {"key": "0" * 32, "kind": "checksum", "args": ARGS}
        raw = json.dumps(wire.new_message("submit", self.clock, body)).encode()
        reply = wire.handle_rpc(self.b, self.id_a.node_id, raw, "0.1.0", self.clock)
        self.assertIn("não atende", reply["error"])


class FilaDeSaidaTest(Base):
    def setUp(self):
        super().setUp()
        self.grant()

    def test_envio_com_resultado(self):
        item, answered = self.deliver(self.enqueue())
        self.assertTrue(answered)
        self.assertEqual((item["state"], item["attempts"]), ("SUCCEEDED", 1))
        self.assertEqual(item["result"]["sha256"], SHA)
        self.assertEqual(self.sync(), [])

    def test_par_fora_do_ar_fica_pendente_e_o_sync_entrega(self):
        self.cut = "ida"
        item, answered = self.deliver(self.enqueue())
        self.assertEqual((item["state"], answered), ("PENDING", False))
        self.assertIn("Connection refused", item["error"])
        self.cut = None
        done = self.sync()
        self.assertEqual([i["state"] for i in done], ["SUCCEEDED"])
        self.assertEqual((done[0]["attempts"], done[0]["error"]), (2, None))

    def test_resposta_perdida_nao_repete_a_execucao(self):
        self.cut = "volta"
        key = self.enqueue()
        self.assertEqual(self.deliver(key)[0]["state"], "PENDING")
        self.assertEqual(self.executions, 1)
        self.cut = None
        self.assertEqual(self.sync()[0]["result"]["sha256"], SHA)
        self.assertEqual((self.delivered, self.executions), (2, 1))

    def test_par_mudo_e_tentado_uma_vez_por_rodada(self):
        self.cut = "ida"
        for _ in range(3):
            self.enqueue()
        with mock.patch.object(self, "runner", side_effect=self.runner) as calls:
            self.assertEqual([i["state"] for i in self.sync()], ["PENDING"] * 3)
        self.assertEqual(calls.call_count, 1)

    def test_prazo_vencido_diz_se_pode_ter_rodado(self):
        never, maybe = self.enqueue(), self.enqueue()
        self.cut = "volta"
        self.deliver(maybe)
        self.now += mesh_tasks.OUTBOX_TTL_S
        before = self.delivered
        states = {i["key"]: i for i in self.sync()}
        self.assertEqual({i["state"] for i in states.values()}, {"EXPIRED"})
        self.assertIn("sem nenhum envio", states[never]["error"])
        self.assertIn("pode ter rodado", states[maybe]["error"])
        self.assertEqual(self.delivered, before)

    def test_limite_de_envios(self):
        self.cut = "ida"
        key = self.enqueue()
        for _ in range(mesh_tasks.OUTBOX_MAX_ATTEMPTS):
            self.assertEqual(self.deliver(key)[0]["state"], "PENDING")
        item, _ = self.deliver(key)
        self.assertEqual((item["state"], item["attempts"]), ("EXPIRED", 20))
        self.assertIn("pode ter rodado", item["error"])

    def test_sync_segue_a_prioridade_e_depois_a_ordem_de_chegada(self):
        peer, keys = self.id_b.node_id, {}
        for name in ("low", "normal", "high", "normal2"):
            level = name.rstrip("2")
            keys[name] = mesh_tasks.enqueue(self.a, peer, "checksum", ARGS, self.clock, level)
        order = [item["key"] for item in self.sync()]
        self.assertEqual(order, [keys[n] for n in ("high", "normal", "normal2", "low")])

    def test_ocupado_fica_pendente_e_recusa_vira_falha(self):
        key = self.enqueue()
        with exclusive(self.b.state_dir / taskqueue.LOCK_NAME):
            self.assertEqual(self.deliver(key)[0]["state"], "PENDING")
        self.assertEqual(self.deliver(key)[0]["state"], "SUCCEEDED")
        missing, _ = self.deliver(self.enqueue({"path": "nao-existe"}))
        self.assertEqual(missing["state"], "FAILED")
        self.assertIn("não é um arquivo", missing["error"])

    def test_relogio_errado_mostra_o_motivo_e_continua_pendente(self):
        key = self.enqueue()

        def late(paths, peer_id, kind, now, body=None):
            return ssh.call(paths, peer_id, kind, self.runner, lambda: now() - 500, body)

        item, answered = mesh_tasks.deliver(self.a, key, self.clock, late)
        self.assertEqual((item["state"], answered), ("PENDING", False))
        self.assertIn("janela de tempo", item["error"])
        state, _age = mesh_tasks.presence(self.a, self.id_b.node_id, self.clock)
        self.assertEqual(state, "ONLINE")

    def test_resposta_hostil_nao_vira_sucesso_nem_mexe_no_terminal(self):
        def answer(result):
            return lambda *_a, **_k: {"ok": True, "result": result}

        def outcome(change):
            key = self.enqueue()
            body = {"key": key, "state": "SUCCEEDED", "result": {}, "error": None, **change}
            return mesh_tasks.deliver(self.a, key, self.clock, answer(body))[0]

        for change in ({"key": "0" * 32}, {"state": "FEITO"}, {"state": []}):
            with self.subTest(change=change):
                self.assertEqual(outcome(change)["state"], "PENDING")
        for result in (None, {"a": {"b": 1}}, {str(i): i for i in range(17)}):
            with self.subTest(result=result):
                self.assertEqual(outcome({"result": result})["state"], "FAILED")
        clean = outcome({"result": {"sha\x1b[2J": "\x1b]0;x\x07" + "a" * 999}})["result"]
        text = json.dumps(clean, ensure_ascii=False)
        self.assertNotIn("\\u001b", text)
        self.assertLess(len(text), 400)

    def test_resposta_atrasada_nao_muda_estado_final(self):
        key = self.enqueue()
        self.deliver(key)
        after = mesh_tasks._update(self.a, key, state="FAILED", error="tarde")
        self.assertEqual(after["state"], "SUCCEEDED")

    def test_pedido_cancelado_por_outro_processo_antes_do_envio_nao_sai(self):
        key = self.enqueue()
        real = mesh_tasks.load_outbox

        def load_then_cancel(paths):
            items = real(paths)
            mesh_tasks.cancel(self.a, key, "feita em outro nó")
            return items

        calls = iter([load_then_cancel])  # só a primeira leitura, a de antes da trava
        with mock.patch.object(mesh_tasks, "load_outbox", lambda paths: next(calls, real)(paths)):
            item, _ = self.deliver(key)
        self.assertEqual((item["state"], item["attempts"], self.delivered), ("CANCELLED", 0, 0))

    def test_dois_envios_ao_mesmo_tempo_contam_dois(self):
        key = self.enqueue()

        def nested(*args, **kwargs):
            """Outro `sync` leu o mesmo pedido antes de este contar o envio."""
            with mock.patch.object(mesh_tasks, "load_outbox", real):
                self.deliver(key)
            return snapshot

        self.cut = "ida"
        real, snapshot = mesh_tasks.load_outbox, mesh_tasks.load_outbox(self.a)
        calls = iter([nested])
        with mock.patch.object(mesh_tasks, "load_outbox", lambda paths: next(calls, real)(paths)):
            self.deliver(key)
        self.assertEqual(real(self.a)[0]["attempts"], 2)

    def test_resposta_atrasada_do_par_antigo_nao_conclui_o_pedido_repassado(self):
        """O agendador passou o pedido adiante enquanto um `sync` ainda esperava o primeiro par."""
        for reply in ({"ok": False, "error": "tarefa não liberada"}, {"ok": True, "result": None}):
            key = self.enqueue()

            def slow(*_args, key=key, reply=reply, **_kwargs):
                mesh_tasks.reassign(self.a, key, "c" * 16)
                return reply

            with self.subTest(reply=reply):
                item, _ = mesh_tasks.deliver(self.a, key, self.clock, slow)
                self.assertEqual((item["state"], item["peer"]), ("PENDING", "c" * 16))
                self.assertIsNone(item["error"])

    def test_limites_da_fila(self):
        with mock.patch.object(mesh_tasks, "OUTBOX_PENDING_LIMIT", 2):
            self.enqueue()
            self.enqueue()
            with self.assertRaisesRegex(MeshError, "cheia"):
                self.enqueue()
        self.sync()
        with mock.patch.object(mesh_tasks, "OUTBOX_HISTORY", 1):
            self.enqueue()
        states = [i["state"] for i in mesh_tasks.load_outbox(self.a)]
        self.assertEqual(states, ["SUCCEEDED", "PENDING"])

    def test_pedido_invalido_nem_entra(self):
        with self.assertRaises(MeshError):
            self.enqueue({"path": "../x"})
        with self.assertRaises(MeshError):
            mesh_tasks.enqueue(self.a, "0" * 16, "checksum", ARGS, self.clock)
        with self.assertRaisesRegex(MeshError, "sem endereço"):
            mesh_tasks.enqueue(self.b, self.id_a.node_id, "checksum", ARGS, self.clock)
        self.assertEqual(mesh_tasks.load_outbox(self.a), [])

    def test_par_revogado_deste_lado_vira_falha(self):
        key = self.enqueue()
        pairing.revoke(self.a, self.a.home, self.id_b.node_id, "cmd")
        self.assertEqual(self.deliver(key)[0]["state"], "FAILED")
        self.assertEqual(self.delivered, 0)

    def test_outbox_corrompida_e_erro_claro(self):
        path = mesh_files(self.a).root / "outbox.json"
        for text in ("{", '{"version": 9, "items": []}', '{"version": 1, "items": [{}]}'):
            with self.subTest(text=text):
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(MeshError):
                    mesh_tasks.load_outbox(self.a)


class FalhaTest(Base):
    """Falha no meio do caminho: o pedido não some, não vira falha à toa e não roda em dobro."""

    def setUp(self):
        super().setUp()
        self.grant()

    def mesh_file(self, name):
        return mesh_files(self.a).root / name

    def test_registro_de_presenca_estragado_nao_estraga_o_pedido(self):
        for text in ("{", "[]", '{"version": 1, "items": {"x": 3}}'):
            with self.subTest(text=text):
                self.mesh_file("contacts.json").write_text(text, encoding="utf-8")
                state = mesh_tasks.presence(self.a, self.id_b.node_id, self.clock)
                self.assertEqual(state, ("UNKNOWN", None))
                self.assertEqual(self.deliver(self.enqueue())[0]["state"], "SUCCEEDED")
                state = mesh_tasks.presence(self.a, self.id_b.node_id, self.clock)
                self.assertEqual(state, ("ONLINE", 0))

    def test_lista_de_pares_estragada_nao_queima_os_pedidos(self):
        keys = [self.enqueue(), self.enqueue()]
        peers = self.mesh_file("peers.json")
        good = peers.read_text(encoding="utf-8")
        peers.write_text(good[:40], encoding="utf-8")
        with self.assertRaisesRegex(MeshError, "peers.json"):
            self.sync()
        self.assertEqual([i["state"] for i in mesh_tasks.load_outbox(self.a)], ["PENDING"] * 2)
        peers.write_text(good, encoding="utf-8")
        self.assertEqual([i["key"] for i in self.sync() if i["state"] == "SUCCEEDED"], keys)

    def test_presenca_que_nao_grava_nao_joga_a_resposta_fora(self):
        real = mesh_tasks._save_store

        def save(paths, name, items):
            if name == "contacts.json":
                raise problem
            real(paths, name, items)

        for problem in (OSError(28, "sem espaço"), MeshBusy("mesh ocupado")):
            with (
                self.subTest(problem=problem),
                mock.patch.object(mesh_tasks, "_save_store", save),
            ):
                self.assertEqual(self.deliver(self.enqueue())[0]["state"], "SUCCEEDED")
                self.cut = "ida"  # e a falha do par continua sendo a do par
                self.assertEqual(self.deliver(self.enqueue())[0]["state"], "PENDING")
                self.cut = None

    def test_problema_deste_no_nao_queima_os_pedidos(self):
        """Sem ssh (no meio de um pkg upgrade) ou com a chave estragada, nada saiu daqui."""
        files = mesh_files(self.a)

        def no_ssh(*_args, **_kwargs):
            raise FileNotFoundError("ssh")

        def damage(path, content):
            def apply():
                good = path.read_bytes()
                path.unlink() if content is None else path.write_bytes(content)
                return lambda: path.write_bytes(good)

            return apply

        def without_ssh():
            patcher = mock.patch.object(self, "runner", no_ssh)
            patcher.start()
            return patcher.stop

        cases = {
            "sem ssh": without_ssh,
            "chave vazia": damage(files.pub, b""),
            "chave fora do utf-8": damage(files.pub, b"\xff\xfe"),
            "sem identidade": damage(files.node, None),
        }
        for name, apply in cases.items():
            keys = [self.enqueue(), self.enqueue()]
            undo = apply()
            with self.subTest(name=name):
                with self.assertRaises(MeshError):
                    self.sync()
                waiting = [i for i in mesh_tasks.load_outbox(self.a) if i["state"] == "PENDING"]
                self.assertEqual([i["key"] for i in waiting], keys)
                if name in ("sem ssh", "sem identidade"):  # nada saiu daqui: não gasta envio
                    self.assertEqual([i["attempts"] for i in waiting], [0, 0])
            undo()
            self.sync()

    def test_fila_do_par_estragada_deixa_o_pedido_pendente(self):
        self.cut = "volta"
        key = self.enqueue()
        self.deliver(key)
        self.cut = None
        path = self.b.state_dir / taskqueue.QUEUE_FILE
        good = path.read_text(encoding="utf-8")
        path.write_text(good[:50], encoding="utf-8")
        item, answered = self.deliver(key)
        self.assertEqual((item["state"], answered), ("PENDING", True))
        self.assertIn("ilegível", item["error"])
        path.write_text(good, encoding="utf-8")
        self.assertEqual(self.deliver(key)[0]["state"], "SUCCEEDED")
        self.assertEqual(self.executions, 1)

    def test_disco_cheio_ao_guardar_a_resposta(self):
        key = self.enqueue()
        real, saves = mesh_tasks.save_state, []

        def save(path, data):
            saves.append(path.name)
            if len(saves) == 3:  # 1: conta o envio; 2: presença; 3: resposta
                raise OSError(28, "sem espaço")
            real(path, data)

        with mock.patch.object(mesh_tasks, "save_state", save), self.assertRaises(OSError):
            self.deliver(key)
        self.assertEqual(saves, ["outbox.json", "contacts.json", "outbox.json"])
        self.assertEqual([i["state"] for i in self.sync()], ["SUCCEEDED"])
        self.assertEqual((self.delivered, self.executions), (2, 1))

    def test_disco_cheio_antes_de_enviar_nao_envia(self):
        key = self.enqueue()
        full = mock.patch.object(mesh_tasks, "save_state", side_effect=OSError(28, "sem espaço"))
        with full, self.assertRaises(OSError):
            self.deliver(key)
        self.assertEqual(self.delivered, 0)

    def restore(self, paths, names):
        """Backup com --path agora; devolve quem põe essa cópia de volta depois."""
        sources = [paths.state_dir / name for name in names]
        made = backup.create_backup(paths, sources)

        def put_back():
            dest = paths.home / "restaurado"
            for file in backup.restore_backup(made.archive, dest, overwrite=True):
                shutil.copy(file, next(s for s in sources if s.name == file.name))

        return put_back

    def test_fila_de_saida_velha_restaurada_reenvia_sem_rodar_de_novo(self):
        self.enqueue()
        put_back = self.restore(self.a, ["mesh/outbox.json"])
        self.sync()
        put_back()
        self.assertEqual([i["state"] for i in self.sync()], ["SUCCEEDED"])
        self.assertEqual((self.delivered, self.executions), (2, 1))
        # Passado o prazo, a cópia velha nem sai: vence com o motivo.
        put_back()
        self.now += mesh_tasks.OUTBOX_TTL_S
        self.assertEqual([i["state"] for i in self.sync()], ["EXPIRED"])
        self.assertEqual(self.delivered, 2)

    def test_fila_velha_restaurada_no_par_roda_de_novo(self):
        """O limite da garantia: sem o registro da chave, a entrega é pelo menos uma vez."""
        self.queue_b().submit("checksum", ARGS)
        put_back = self.restore(self.b, ["tasks.json"])
        self.cut = "volta"
        key = self.enqueue()
        self.deliver(key)
        put_back()
        self.cut = None
        self.assertEqual(self.deliver(key)[0]["state"], "SUCCEEDED")
        self.assertEqual(self.executions, 2)

    def test_nonces_velhos_restaurados_nao_repetem_a_tarefa(self):
        """O nonce volta, mas a chave do pedido ainda segura a repetição."""
        self.submit_raw()
        put_back = self.restore(self.b, ["mesh/nonces.json"])
        body = {"key": secrets.token_hex(16), "kind": "checksum", "args": ARGS}
        raw = json.dumps(wire.new_message("submit", self.clock, body)).encode()
        self.assertTrue(self.receive(raw)["ok"])
        self.assertIn("replay", self.receive(raw)["error"])
        put_back()
        self.assertTrue(self.receive(raw)["ok"])
        self.assertEqual(self.executions, 2)  # uma por chave, não três
        self.now += wire.CLOCK_SKEW_S + 1
        self.assertIn("janela de tempo", self.receive(raw)["error"])


class RevogaTest(Base):
    """Revogar ou tirar a liberação vale também para o que já estava na fila ou a caminho."""

    def setUp(self):
        super().setUp()
        self.grant()
        self.kinds = mock.patch.dict(KINDS, {"checksum": replace(self.kind, execute=self.flaky)})

    def flaky(self, _root, _args):
        self.executions += 1
        raise OSError(5, "erro de leitura")

    def leave_queued(self):
        with self.kinds:
            self.assertEqual(self.submit_raw()["result"]["state"], "QUEUED")

    def states(self):
        return [t["state"] for t in self.queue_b().list_tasks()]

    def test_revogar_e_tirar_a_liberacao_esvaziam_a_fila_do_par(self):
        local = self.queue_b().submit("checksum", ARGS)
        self.leave_queued()
        mesh_tasks.deny(self.b, self.id_a.node_id, "checksum")
        self.assertEqual(self.states(), ["QUEUED", "CANCELLED"])
        self.grant()
        self.leave_queued()
        done = mesh_tasks.revoke(self.b, self.b.home, self.id_a.node_id, "cmd")
        self.assertEqual((done.cancelled, done.loose, done.problem), (1, [], None))
        self.assertEqual(self.queue_b().get(local["id"])["state"], "QUEUED")

    def test_repetir_revoke_ou_deny_termina_a_limpeza_da_fila(self):
        """Fila ocupada ou processo morto deixam tarefas que tomam vaga deste nó."""
        busy = mock.patch.object(
            taskqueue.TaskQueue, "cancel_remote", side_effect=taskqueue.TaskBusy("ocupada")
        )
        self.leave_queued()
        with busy, self.assertRaisesRegex(MeshError, "continuam na fila"):
            mesh_tasks.deny(self.b, self.id_a.node_id, "checksum")
        mesh_tasks.deny(self.b, self.id_a.node_id, "checksum")
        self.assertEqual(self.states(), ["CANCELLED"])
        self.grant()
        self.leave_queued()
        with busy:
            done = mesh_tasks.revoke(self.b, self.b.home, self.id_a.node_id, "cmd")
        self.assertIn("continuam na fila", done.problem)
        done = mesh_tasks.revoke(self.b, self.b.home, self.id_a.node_id, "cmd")
        self.assertEqual((done.cancelled, done.problem), (1, None))
        self.assertEqual(self.queue_b().open_count(), 0)
        with self.assertRaisesRegex(MeshError, "já revogado"):
            mesh_tasks.revoke(self.b, self.b.home, self.id_a.node_id, "cmd")

    def test_tarefa_de_par_revogado_nao_roda_mesmo_que_tenha_ficado(self):
        self.leave_queued()
        before = self.executions
        pairing.revoke(self.b, self.b.home, self.id_a.node_id, "cmd")  # sem limpar a fila
        (task,) = self.queue_b().run_pending()
        self.assertEqual((task["state"], self.executions), ("CANCELLED", before))
        self.assertIn("liberação", task["error"])

    def test_pares_ilegiveis_nao_rodam_nem_apagam_a_tarefa(self):
        self.leave_queued()
        before = self.executions
        mesh_files(self.b).peers.write_text("{", encoding="utf-8")
        self.assertEqual(self.queue_b().run_pending(), [])
        self.assertEqual((self.states(), self.executions), (["QUEUED"], before))

    def test_fila_estragada_nao_impede_a_revogacao(self):
        write(self.b.state_dir / taskqueue.QUEUE_FILE, "{")
        done = mesh_tasks.revoke(self.b, self.b.home, self.id_a.node_id, "cmd")
        self.assertIn("continuam na fila", done.problem)
        self.assertEqual(pairing.load_peers(self.b)[self.id_a.node_id]["state"], "REVOKED")

    def test_revogar_no_meio_do_pedido_impede_a_execucao(self):
        def deny():
            mesh_tasks.deny(self.b, self.id_a.node_id, "checksum")

        def revoke():
            pairing.revoke(self.b, self.b.home, self.id_a.node_id, "cmd")

        real = self.measure
        for cut in (deny, revoke):
            self.grant()
            with self.subTest(cut=cut.__name__):

                def measure(open_tasks, cut=cut):
                    cut()
                    return real(open_tasks)

                with mock.patch.object(self, "measure", measure):
                    reply = self.submit_raw()
                self.assertEqual(reply["result"]["state"], "CANCELLED", reply)
                self.assertEqual(self.executions, 0)

    def test_nome_longo_demais_falha_de_vez(self):
        reply = self.submit_raw(args={"path": "a" * 300})
        self.assertEqual(reply["result"]["state"], "FAILED")
        self.assertEqual(self.queue_b().open_count(), 0)


class ParHostilTest(Base):
    """O que um par manda não derruba quem chama nem segura os pedidos dos outros."""

    def setUp(self):
        super().setUp()
        self.grant()
        self.bad = "f" * 16
        endpoint = pairing.make_endpoint("127.0.0.1", 23, "user", key_line())
        key = parse_public_key(key_line())
        plan = pairing.plan_pair(self.a, self.bad, "mau", key.line, key.fingerprint, endpoint)
        pairing.apply_pair(self.a, self.a.home, plan, "cmd")
        self.asked = 0

    def queue_up(self, count):
        for _ in range(count):
            mesh_tasks.enqueue(self.a, self.bad, "checksum", ARGS, self.clock, "high")
        self.enqueue()

    def hostile(self, answer):
        good = self.runner

        def run(argv, input=None, timeout=None):  # noqa: A002
            if argv[argv.index("-p") + 1] != "23":
                return good(argv, input, timeout)
            self.asked += 1
            return subprocess.CompletedProcess(argv, 0, answer(json.loads(input)), b"")

        return mock.patch.object(self, "runner", run)

    def test_resposta_ruim_nao_para_o_sync(self):
        for raw in (b"\xff", b"[" * 12000 + b"]" * 12000, b"x" * 70000):
            with self.subTest(raw=raw[:3]):
                self.queue_up(2)
                self.asked = 0
                with self.hostile(lambda _sent, raw=raw: raw):
                    states = {i["peer"]: i["state"] for i in self.sync()}
                self.assertEqual(states, {self.bad: "PENDING", self.id_b.node_id: "SUCCEEDED"})
                self.assertEqual(self.asked, 1)

    def test_par_lento_que_responde_nao_gasta_a_rodada_toda(self):
        self.queue_up(10)
        clock = [0.0]

        def slow(sent):
            clock[0] += 9
            return json.dumps({"v": 1, "id": sent["id"], "ok": False, "error": "x", "retry": True})

        with (
            self.hostile(slow),
            mock.patch.object(mesh_tasks.time, "monotonic", lambda: clock[0]),
        ):
            states = [i["state"] for i in self.sync() if i["peer"] != self.bad]
        self.assertEqual((states, self.asked), (["SUCCEEDED"], 2))


class PresencaTest(Base):
    def state(self):
        return mesh_tasks.presence(self.a, self.id_b.node_id, self.clock)

    def ping(self):
        mesh_tasks.contact(self.a, self.id_b.node_id, "ping", None, self.clock, self.caller)

    def test_ciclo(self):
        self.assertEqual(self.state(), ("UNKNOWN", None))
        self.ping()
        self.assertEqual(self.state(), ("ONLINE", 0))
        self.now += mesh_tasks.PRESENCE_TTL_S + 1
        self.assertEqual(self.state(), ("UNKNOWN", 121))
        self.cut = "ida"
        with self.assertRaises(LinkError):
            self.ping()
        self.assertEqual(self.state(), ("OFFLINE", 121))
        self.now += mesh_tasks.PRESENCE_TTL_S + 1
        self.assertEqual(self.state()[0], "UNKNOWN")

    def test_relogio_que_voltou_nao_vale_como_medida(self):
        self.ping()
        self.now -= 1000
        self.assertEqual(self.state(), ("UNKNOWN", None))


class CliTest(Base):
    def run_a(self, action, ctx=None, **values):
        base = {"apply": False, "yes": False, "peer_id": self.id_b.node_id, "kind": "checksum"}
        args = argparse.Namespace(action=action, path="config.toml", **{**base, **values})
        with (
            mock.patch.object(mesh_tasks.enqueue, "__defaults__", (self.clock, "normal")),
            mock.patch.object(mesh_tasks.deliver, "__defaults__", (self.clock, self.caller)),
            mock.patch.object(mesh_tasks.sync, "__defaults__", (self.clock, self.caller)),
            mock.patch.object(mesh_tasks.contact, "__defaults__", (None, self.clock, self.caller)),
            mock.patch.object(mesh_tasks.presence, "__defaults__", (self.clock,)),
        ):
            return node.run(args, ctx or self.ctx_a)

    def test_simulacao_nao_grava_nem_envia(self):
        self.run_a("submit")
        self.run_a("sync")
        for flags in ({}, {"apply": True}):
            self.run_a("grant", self.ctx_b, peer_id=self.id_a.node_id, **flags)
        self.assertEqual(mesh_tasks.load_outbox(self.a), [])
        self.assertNotIn("grants", pairing.load_peers(self.b)[self.id_a.node_id])
        self.assertEqual(self.delivered, 0)
        self.assertTrue(all("[simulação]" in line for line in self.lines + self.lines_b))

    def test_fluxo_completo(self):
        self.run_a("grant", self.ctx_b, peer_id=self.id_a.node_id, apply=True, yes=True)
        self.cut = "ida"
        self.assertEqual(self.run_a("submit", apply=True), 0)
        self.assertIn("1 pendente(s)", self.lines[-1])
        self.assertEqual(self.run_a("check", peer_id=None), 1)
        self.assertIn("OFFLINE", self.lines[-1])
        self.cut = None
        self.assertEqual(self.run_a("sync", apply=True), 0)
        self.assertIn(f"  sha256: {SHA}", self.lines)
        self.assertEqual(self.run_a("check"), 0)
        self.assertIn("ONLINE", self.lines[-1])
        self.run_a("outbox")
        self.assertTrue(any("SUCCEEDED checksum config.toml" in line for line in self.lines))
        self.run_a("list")
        self.assertIn("ONLINE", self.lines[-1])
        self.run_a("list", self.ctx_b)
        self.assertIn("roda aqui: checksum", self.lines_b[-1])
        self.run_a("deny", self.ctx_b, peer_id=self.id_a.node_id, apply=True)
        self.assertEqual(self.run_a("submit", apply=True), 1)

    def test_check_de_par_desconhecido(self):
        with self.assertRaises(UserError):
            self.run_a("check", peer_id="0" * 16)

    def test_fila_gravada_com_escape_continua_legivel_e_sai_limpa(self):
        evil = "x\x1b]0;PWN\x07\x1b[2J\nlinha falsa\u202e"
        task = self.queue_b().submit("checksum", ARGS)
        path = self.b.state_dir / taskqueue.QUEUE_FILE
        data = json.loads(path.read_text(encoding="utf-8"))
        data["tasks"][0].update(args={"path": evil}, kind="checksum")
        path.write_text(json.dumps(data), encoding="utf-8")

        def cli(action, **values):
            args = argparse.Namespace(action=action, apply=True, yes=False, **values)
            return tasks.run(args, self.ctx_b)

        self.assertEqual(cli("run"), 1)
        self.assertIn("\x1b", self.queue_b().get(task["id"])["error"])
        cli("list")
        cli("show", id=task["id"])
        self.assertTrue(any("PWN" in line for line in self.lines_b))
        self.assertTrue(all(line.isprintable() for line in self.lines_b), self.lines_b)

    def test_call_limpa_o_que_vem_do_par(self):
        evil = {"ok": True, "result": {"x\x1b": {"y": "\x1b[2J"}, "z": ["a\x07"]}}
        with mock.patch.object(mesh_tasks, "contact", return_value=evil):
            node.run(
                argparse.Namespace(action="call", peer_id="p", type="status", json=False),
                self.ctx_a,
            )
        self.assertTrue(all(line.isprintable() for line in self.lines), self.lines)


if __name__ == "__main__":
    unittest.main()
