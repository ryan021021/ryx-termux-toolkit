"""O que o painel lê (ADR-0012): fonte real ou desconhecido, e a mesma permissão da CLI."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ryx import mesh, mesh_tasks, panel_data
from ryx.modules import UserError
from ryx.panel_data import Service
from ryx.taskqueue import TaskError, open_queue
from tests.helpers import make_ctx, write

PEER = "a1b2c3d4e5f60718"
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI" + "A" * 43
SECRET = "sk-" + "a1B2" * 8


def tree(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class PanelCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.ctx, self.lines = make_ctx(self.root)
        write(self.ctx.paths.config_dir / "a.txt", "conteudo-da-tarefa")
        self.now = 1000.0
        self.service = Service(self.ctx, {"PATH": ""}, lambda: self.now)
        self.queue = open_queue(self.ctx.paths)

    def queued(self):
        return self.queue.submit("checksum", {"path": "a.txt"})["id"]

    def add_peer(self, **extra):
        peer = {"name": "bancada", "key": KEY, "state": "AUTHORIZED", "fingerprint": "SHA256:x"}
        endpoint = {"host": "10.0.0.9", "port": 8022, "user": "u0", "host_key": KEY}
        mesh.save_peers(self.ctx.paths, {PEER: {**peer, "endpoint": endpoint, **extra}})


class SnapshotTest(PanelCase):
    def test_vazio_nao_inventa_nada_e_nao_grava(self):
        before = tree(self.root)
        found = self.service.snapshot()
        self.assertEqual(tree(self.root), before)
        self.assertEqual((found["tasks"]["total"], found["tasks"]["items"]), (0, []))
        self.assertEqual(found["outbox"]["items"], [])
        self.assertIsNone(found["mesh"]["node_id"])
        self.assertEqual(found["mesh"]["peers"], [])
        self.assertFalse(found["log"]["exists"])
        json.dumps(found, allow_nan=False)

    def test_medida_ausente_sai_como_nula_e_nao_como_zero(self):
        empty = self.root / "nada"
        real = panel_data.measure_facts
        with mock.patch.object(
            panel_data,
            "measure_facts",
            lambda *args: real(*args, meminfo=empty, supply=empty),
        ):
            node = self.service.snapshot()["node"]
        for name in ("mem_available_mb", "battery_percent", "charging", "temperature_c"):
            self.assertIsNone(node[name], name)
        self.assertEqual(node["open_tasks"], 0)

    def test_tarefa_com_historico_e_erro_sem_o_conteudo(self):
        failed = self.queue.submit("checksum", {"path": "sumiu.txt"})["id"]
        text = f'nome = "{SECRET}"'
        done = self.queue.submit("validate-config", {"text": text})["id"]
        self.queue.run_pending()
        queued = self.queued()
        found = self.service.snapshot()
        items = {item["id"]: item for item in found["tasks"]["items"]}
        self.assertIn("não é um arquivo existente", items[failed]["error"])
        self.assertEqual(
            [step["to"] for step in items[failed]["history"]],
            ["VALIDATED", "QUEUED", "RUNNING", "FAILED"],
        )
        self.assertEqual(items[done]["input"], f"texto de {len(text)} caracteres")
        self.assertTrue(items[done]["has_result"])
        self.assertTrue(items[queued]["can_cancel"])
        self.assertFalse(items[failed]["can_cancel"])
        self.assertEqual(found["tasks"]["counts"], {"FAILED": 1, "SUCCEEDED": 1, "QUEUED": 1})
        self.assertNotIn(SECRET, json.dumps(found))

    def test_tarefa_rodando_com_prazo_vencido_e_marcada(self):
        task_id = self.queued()
        self.queue._claim(task_id)
        self.assertFalse(self.service.snapshot()["tasks"]["items"][0]["lease_expired"])
        data = json.loads(self.queue.path.read_text())
        data["tasks"][0]["lease_until"] = "2020-01-01T00:00:00+00:00"
        self.queue.path.write_text(json.dumps(data))
        self.assertTrue(self.service.snapshot()["tasks"]["items"][0]["lease_expired"])

    def test_tarefas_abertas_nao_vem_da_medida_guardada(self):
        self.service.snapshot()
        self.queued()
        self.assertEqual(self.service.snapshot()["node"]["open_tasks"], 1)

    def test_lista_longa_diz_quantas_ficaram_de_fora(self):
        for _ in range(4):
            last = self.queued()
        with mock.patch.object(panel_data, "LIST_LIMIT", 3):
            tasks = self.service.snapshot()["tasks"]
        self.assertEqual((tasks["total"], len(tasks["items"])), (4, 3))
        self.assertEqual(tasks["items"][0]["id"], last)

    def test_presenca_sem_contato_ou_vencida_e_desconhecida(self):
        self.add_peer()
        self.assertIsNone(self.service.snapshot()["mesh"]["peers"][0]["presence"])

        def reply(*_args, **_kwargs):
            return {"ok": True, "result": {}}

        mesh_tasks.contact(self.ctx.paths, PEER, "ping", caller=reply)
        self.assertEqual(self.service.snapshot()["mesh"]["peers"][0]["presence"], "ONLINE")
        mesh_tasks.contact(self.ctx.paths, PEER, "ping", now=lambda: 1000, caller=reply)
        self.assertIsNone(self.service.snapshot()["mesh"]["peers"][0]["presence"])

    def test_liberacao_so_a_que_vale(self):
        self.add_peer(grants={"checksum": "0" * 64})
        self.assertEqual(self.service.snapshot()["mesh"]["peers"][0]["grants"], [])
        mesh_tasks.grant(self.ctx.paths, PEER, "checksum")
        peer = self.service.snapshot()["mesh"]["peers"][0]
        self.assertEqual(peer["grants"], ["checksum"])
        self.assertNotIn("AAAAC3", json.dumps(peer))

    def test_nao_chama_par_nem_modelo(self):
        self.add_peer()
        write(
            self.ctx.paths.user_config,
            '[ai]\nadapter = "claude"\nclaude_max_usd = 1.0\nllama_url = "http://127.0.0.1:9"\n',
        )
        with (
            mock.patch.object(mesh, "call", side_effect=AssertionError("rede")),
            mock.patch("ryx.providers.LlamaServer.probe", side_effect=AssertionError("llama")),
            mock.patch("ryx.providers.ClaudeCode.probe", side_effect=AssertionError("claude")),
        ):
            found = self.service.snapshot()
        states = {item["name"]: item["state"] for item in found["ai"]["adapters"]}
        self.assertEqual(states, {"rules": "HEALTHY", "llama": None, "claude": None})
        self.assertEqual([a["name"] for a in found["ai"]["adapters"] if a["chosen"]], ["claude"])

    def test_adaptador_sem_configuracao_diz_o_estado_real(self):
        found = self.service.snapshot()["ai"]["adapters"]
        states = {item["name"]: item["state"] for item in found}
        self.assertEqual(states["llama"], "CONFIGURATION_REQUIRED")
        self.assertEqual(states["claude"], "DISABLED")

    def test_secao_ilegivel_vira_erro_e_nao_vazio(self):
        write(self.queue.path, "{")
        write(mesh.mesh_files(self.ctx.paths).peers, "[]")
        found = self.service.snapshot()
        self.assertEqual(found["tasks"]["status"], "error")
        self.assertNotIn("items", found["tasks"])
        self.assertEqual(found["mesh"]["status"], "error")
        self.assertIsNone(found["node"]["open_tasks"])
        self.assertEqual(found["ai"]["status"], "ok")

    def test_registro_com_campo_faltando_nao_vaza_detalhe(self):
        write(
            self.queue.path,
            json.dumps({"version": 1, "tasks": [{"id": "x", "state": "QUEUED"}]}),
        )
        tasks = self.service.snapshot()["tasks"]
        self.assertEqual(tasks["status"], "error")
        self.assertIn("lista de tarefas inválida", tasks["detail"])  # o mesmo aviso da CLI

    def test_erro_inesperado_na_leitura_nao_vaza_detalhe(self):
        with mock.patch.object(panel_data, "read_tasks", side_effect=KeyError("segredo")):
            tasks = self.service.snapshot()["tasks"]
        self.assertEqual(
            (tasks["status"], tasks["detail"]), ("error", "dado com formato inesperado")
        )

    def test_log_mascarado_limitado_e_sem_controle(self):
        lines = [f"linha {n}" for n in range(9000)] + [f"token={SECRET}", "\x1b[31mvermelho\u202e"]
        write(self.ctx.paths.log_file, "\n".join(lines) + "\n")
        log = self.service.snapshot()["log"]
        self.assertEqual(len(log["lines"]), panel_data.LOG_LINES)
        self.assertNotIn(SECRET, json.dumps(log))
        self.assertEqual(log["lines"][-1], "?[31mvermelho?")

    def test_linha_de_log_cortada_no_comeco_nao_aparece(self):
        write(self.ctx.paths.log_file, "token=" + "z" * panel_data.LOG_TAIL_BYTES + "\nfim\n")
        self.assertEqual(self.service.snapshot()["log"]["lines"], ["fim"])

    def test_medida_repetida_usa_a_guardada_ate_vencer(self):
        with mock.patch.object(panel_data, "measure", wraps=panel_data.measure) as measure:
            self.service.snapshot()
            self.service.snapshot()
            self.assertEqual(measure.call_count, 1)
            self.now += panel_data.MEASURE_TTL_S + 1
            self.service.snapshot()
            self.assertEqual(measure.call_count, 2)


class CancelTest(PanelCase):
    def state(self, task_id):
        return self.queue.get(task_id)["state"]

    def test_simula_primeiro_e_so_cancela_com_o_plano(self):
        task_id = self.queued()
        before = tree(self.root)
        plan = self.service.cancel(task_id, None)
        self.assertEqual(tree(self.root), before)
        self.assertFalse(plan["applied"])
        self.assertIn("[simulação]", plan["lines"][0])
        done = self.service.cancel(task_id, plan["plan"])
        self.assertTrue(done["applied"])
        self.assertEqual(self.state(task_id), "CANCELLED")

    def test_quem_decide_e_o_decide_da_cli(self):
        task_id = self.queued()
        plan = self.service.cancel(task_id, None)["plan"]
        denied = mock.Mock(execute=False, reason="negado")
        with mock.patch("ryx.modules.tasks.decide", return_value=denied) as decide:
            self.service.cancel(task_id, plan)
        decide.assert_called_once()
        self.assertEqual(self.state(task_id), "QUEUED")

    def test_plano_de_outra_tarefa_ou_vencido_nao_vale(self):
        one, two = self.queued(), self.queued()
        plan = self.service.cancel(one, None)["plan"]
        with self.assertRaisesRegex(UserError, "mudou"):
            self.service.cancel(two, plan)
        data = json.loads(self.queue.path.read_text())
        data["tasks"][0]["updated_at"] = "2020-01-01T00:00:00+00:00"
        self.queue.path.write_text(json.dumps(data))
        with self.assertRaisesRegex(UserError, "mudou"):
            self.service.cancel(one, plan)
        self.assertEqual([self.state(one), self.state(two)], ["QUEUED", "QUEUED"])

    def test_so_cancela_na_fila_e_so_o_que_existe(self):
        task_id = self.queued()
        self.queue.run_one(task_id)
        with self.assertRaisesRegex(UserError, "SUCCEEDED"):
            self.service.cancel(task_id, None)
        with self.assertRaisesRegex(TaskError, "não encontrada"):
            self.service.cancel("0" * 12, None)

    def test_modulo_desligado_fecha_a_secao_e_a_acao_na_hora(self):
        task_id = self.queued()
        plan = self.service.cancel(task_id, None)["plan"]
        write(
            self.ctx.paths.config_dir / "modules.toml",
            "[modules]\ntasks = false\nnode = false\nai = false\n",
        )
        with self.assertRaisesRegex(UserError, "desligado"):
            self.service.cancel(task_id, plan)
        self.assertEqual(self.state(task_id), "QUEUED")
        found = self.service.snapshot()
        for name in ("tasks", "mesh", "outbox", "ai"):
            self.assertEqual(found[name]["status"], "off", name)
            self.assertNotIn("items", found[name])

    def test_config_invalida_so_deixa_o_diagnostico(self):
        task_id = self.queued()
        plan = self.service.cancel(task_id, None)["plan"]
        for name in ("config.toml", "modules.toml"):
            with self.subTest(name):
                path = write(self.ctx.paths.config_dir / name, "[modules]\nnada = 1\n")
                with self.assertRaises(UserError):
                    self.service.cancel(task_id, plan)
                self.now += 100
                found = self.service.snapshot()
                self.assertEqual(found["tasks"]["status"], "error")
                self.assertEqual(found["health"]["result"], "fail")
                path.unlink()
        self.assertEqual(self.state(task_id), "QUEUED")


if __name__ == "__main__":
    unittest.main()
