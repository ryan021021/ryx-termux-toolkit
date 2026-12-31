"""O que o painel lê (ADR-0012): fonte real ou desconhecido, e a mesma permissão da CLI."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from ryx.ai import accounts, colab, grok
from ryx.core.outcome import UserError
from ryx.core.paths import mesh_files
from ryx.core.permissions import Risk
from ryx.core.profiles import PROFILES
from ryx.core.state import update_state
from ryx.dashboard.service import Service, base, gates, readings
from ryx.dashboard.service.gates import packages_gate
from ryx.dashboard.service.readings import LOG_LINES, LOG_TAIL_BYTES
from ryx.host import upkeep
from ryx.modules import packages
from ryx.network import mesh_tasks, ssh
from ryx.network.mesh_tasks import open_queue
from ryx.network.meshstore import save_peers
from ryx.ops import routines
from ryx.work import scheduler
from ryx.work.kinds import TaskError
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
        save_peers(self.ctx.paths, {PEER: {**peer, "endpoint": endpoint, **extra}})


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
        real = readings.measure_facts
        with mock.patch.object(
            readings,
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
        with mock.patch.object(readings, "LIST_LIMIT", 3):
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

    def test_catalogo_vem_do_parser_e_so_com_modulo_ligado(self):
        found = {item["command"]: item["help"] for item in self.service.commands()["items"]}
        self.assertEqual(found["ryx node diag"], "explica por que este nó não fala com um par")
        self.assertIn("ryx server start", found)
        self.assertNotIn("ryx server", found)  # só o que dá para rodar, não o grupo
        write(self.ctx.paths.config_dir / "modules.toml", "[modules]\nserver = false\n")
        names = {item["command"] for item in self.service.commands()["items"]}
        self.assertFalse([name for name in names if name.startswith("ryx server")])

    def test_nao_chama_par_nem_modelo(self):
        self.add_peer()
        write(
            self.ctx.paths.user_config,
            '[ai]\nadapter = "claude"\nclaude_max_usd = 1.0\nllama_url = "http://127.0.0.1:9"\n',
        )
        settings = colab.Settings("https://exemplo.trycloudflare.com", "t" * 32, "modelo")
        colab.save(self.ctx.paths, settings)
        grok.save(self.ctx.paths, grok.Settings("xai-" + "a" * 40))
        with (
            mock.patch.object(ssh, "call", side_effect=AssertionError("rede")),
            mock.patch("ryx.ai.adapters.grok.Grok.probe", side_effect=AssertionError("grok")),
            mock.patch("ryx.ai.adapters.colab.Colab.probe", side_effect=AssertionError("colab")),
            mock.patch(
                "ryx.ai.adapters.llama.LlamaServer.probe", side_effect=AssertionError("llama")
            ),
            mock.patch(
                "ryx.ai.adapters.claude.ClaudeCode.probe", side_effect=AssertionError("claude")
            ),
        ):
            found = self.service.snapshot()
        states = {item["name"]: item["state"] for item in found["ai"]["adapters"]}
        unknown = {"llama": None, "colab": None, "claude": None, "grok": None}
        self.assertEqual(states, {"rules": "HEALTHY", "mesh": "UNAVAILABLE", **unknown})
        self.assertEqual([a["name"] for a in found["ai"]["adapters"] if a["chosen"]], ["claude"])

    def test_adaptador_sem_configuracao_diz_o_estado_real(self):
        found = self.service.snapshot()["ai"]["adapters"]
        states = {item["name"]: item["state"] for item in found}
        self.assertEqual(states["llama"], "CONFIGURATION_REQUIRED")
        self.assertEqual(states["claude"], "DISABLED")

    def test_secao_ilegivel_vira_erro_e_nao_vazio(self):
        write(self.queue.path, "{")
        write(mesh_files(self.ctx.paths).peers, "[]")
        found = self.service.snapshot()
        self.assertEqual(found["tasks"]["status"], "error")
        self.assertNotIn("items", found["tasks"])
        self.assertEqual(found["mesh"]["status"], "error")
        self.assertIsNone(found["node"]["open_tasks"])
        write(accounts.secret_path(self.ctx.paths), "{")
        found = self.service.snapshot()["ai"]
        self.assertEqual(found["status"], "ok")
        states = {item["name"]: item["state"] for item in found["adapters"]}
        self.assertEqual(states["contas"], "CONFIGURATION_REQUIRED")
        self.assertEqual(states["rules"], "HEALTHY")

    def test_registro_com_campo_faltando_nao_vaza_detalhe(self):
        write(
            self.queue.path,
            json.dumps({"version": 1, "tasks": [{"id": "x", "state": "QUEUED"}]}),
        )
        tasks = self.service.snapshot()["tasks"]
        self.assertEqual(tasks["status"], "error")
        self.assertIn("lista de tarefas inválida", tasks["detail"])  # o mesmo aviso da CLI

    def test_erro_inesperado_na_leitura_nao_vaza_detalhe(self):
        with mock.patch.object(readings, "read_tasks", side_effect=KeyError("segredo")):
            tasks = self.service.snapshot()["tasks"]
        self.assertEqual(
            (tasks["status"], tasks["detail"]), ("error", "dado com formato inesperado")
        )

    def test_log_mascarado_limitado_e_sem_controle(self):
        lines = [f"linha {n}" for n in range(9000)] + [f"token={SECRET}", "\x1b[31mvermelho\u202e"]
        write(self.ctx.paths.log_file, "\n".join(lines) + "\n")
        log = self.service.snapshot()["log"]
        self.assertEqual(len(log["lines"]), LOG_LINES)
        self.assertNotIn(SECRET, json.dumps(log))
        self.assertEqual(log["lines"][-1], "vermelho?")

    def test_linha_de_log_cortada_no_comeco_nao_aparece(self):
        write(self.ctx.paths.log_file, "token=" + "z" * LOG_TAIL_BYTES + "\nfim\n")
        self.assertEqual(self.service.snapshot()["log"]["lines"], ["fim"])

    def test_medida_repetida_usa_a_guardada_ate_vencer(self):
        with mock.patch.object(readings, "measure", wraps=readings.measure) as measure:
            self.service.snapshot()
            self.service.snapshot()
            self.assertEqual(measure.call_count, 1)
            self.now += base.MEASURE_TTL_S + 1
            self.service.snapshot()
            self.assertEqual(measure.call_count, 2)

    def test_painel_no_ar_mostra_a_ultima_medida_e_renova_por_tras(self):
        self.service.lasting = True
        go, done = threading.Event(), threading.Event()
        numbers = iter(range(9))

        def slow(_ctx):
            number = next(numbers)
            if number:
                go.wait(5)
                done.set()
            return {"result": number}

        def seen():
            found = self.service.snapshot()
            return found["health"]["result"], found["renewing"]

        with mock.patch.object(readings, "measure", slow):
            self.assertEqual(seen(), (0, False))
            self.now += base.MEASURE_TTL_S + 1
            self.assertEqual(seen(), (0, True))  # não esperou a medida lenta
            self.assertEqual(seen()[0], 0)  # nem abriu uma terceira
            go.set()
            self.assertTrue(done.wait(5))
            for _ in range(200):
                if not self.service._behind:
                    break
                time.sleep(0.01)
            self.assertEqual(seen(), (1, False))
            self.now += base.STALE_S + 1
            self.assertEqual(seen()[0], 2)  # velha demais: espera a nova

    def test_loja_diz_desligado_quando_ninguem_ligou(self):
        self.assertIs(self.service.store_state()["auto"], False)
        upkeep.set_nightly(self.ctx.paths, True, upkeep.UPDATE)
        self.assertIs(self.service.store_state()["auto"], True)


class PolicyTest(PanelCase):
    def config(self, text):
        write(self.ctx.paths.user_config, text)

    def policy(self, **facts):
        empty = dict.fromkeys(scheduler.Facts().as_dict())
        with mock.patch.object(readings, "measure_node", lambda _ctx: {**empty, **facts}):
            self.now += base.MEASURE_TTL_S + 1
            return self.service.snapshot()["policy"]

    def test_limites_do_perfil_que_esta_na_config(self):
        self.assertEqual(self.policy(mem_total_mb=8000)["profile"], "personal")
        self.config('[worker]\nprofile = "worker"\n[ai]\nclaude_max_usd = 0.25\n')
        found = self.policy(mem_total_mb=8000, mobile=True)
        wanted = PROFILES["worker"]
        self.assertEqual(found["limits"], {name: getattr(wanted, name) for name in found["limits"]})
        self.assertIn("max_open_tasks", found["limits"])
        self.assertEqual((found["tightened"], found["mobile"]), (False, True))
        self.assertEqual((found["ai_max_usd"], found["ai_enabled"]), (0.25, True))

    def test_perfil_trocado_vale_na_hora_mesmo_com_medida_guardada(self):
        self.service.snapshot()
        self.config('[worker]\nprofile = "dedicated"\n')
        self.assertEqual(self.service.snapshot()["policy"]["profile"], "dedicated")

    def test_pouca_memoria_aperta_e_memoria_nao_medida_fica_desconhecida(self):
        self.config('[worker]\nprofile = "worker"\n')
        small = self.policy(mem_total_mb=1800)
        self.assertEqual(
            (small["tightened"], small["limits"]["heavy"], small["limits"]["max_open_tasks"]),
            (True, False, 1),
        )
        unknown = self.policy()
        self.assertIsNone(unknown["tightened"])
        self.assertIsNone(unknown["mobile"])
        self.assertTrue(unknown["limits"]["heavy"])

    def routines(self, **budget):
        """O que o painel diz de `backup-config` com esse orçamento."""
        old = routines.ROUTINES["backup-config"]
        new = replace(old, budget=replace(old.budget, **budget))
        with mock.patch.dict(routines.ROUTINES, {old.name: new}):
            items = self.service.snapshot()["routines"]["items"]
        self.assertEqual([item["name"] for item in items], list(routines.ROUTINES))
        return next(item for item in items if item["name"] == old.name)

    def test_rotina_traz_o_orcamento_inteiro(self):
        given = {
            "max_attempts": 4,
            "cooldown_seconds": 90,
            "max_runtime_seconds": 7,
            "allow_cellular_data": True,
        }
        found = self.routines(**given)
        self.assertEqual({name: found[name] for name in given}, given)
        self.assertTrue(found["enabled"])
        self.assertFalse(found["require_charging"])
        self.assertIsNone(found["refusal"])

    def test_confirmacao_e_a_que_a_cli_pede(self):
        self.assertFalse(self.routines(require_confirmation=False)["needs_yes"])
        self.assertTrue(self.routines(require_confirmation=True)["needs_yes"])
        for item in self.service.snapshot()["routines"]["items"]:
            if routines.ROUTINES[item["name"]].risk is Risk.SENSITIVE:
                self.assertTrue(item["needs_yes"], item["name"])

    def test_rotina_desligada_ou_em_pausa_traz_o_motivo_da_cli(self):
        off = self.routines(enabled=False)
        self.assertFalse(off["enabled"])
        self.assertIn("desligada", off["refusal"])
        run = {"last_run_at": routines._now()}
        update_state(
            self.ctx.paths.state_file,
            lambda state: state["automation"].update({"backup-config": run}),
        )
        self.assertIn("em pausa", self.routines(cooldown_seconds=600)["refusal"])
        self.assertIsNone(self.routines()["refusal"])

    def test_rotina_com_historico_ilegivel_nao_aparece_como_pronta(self):
        write(self.ctx.paths.state_file, "{")
        self.assertIn("ilegível", self.routines(cooldown_seconds=600)["refusal"])

    def test_tomada_e_medida_uma_vez_por_janela(self):
        reply = (None, "sem medida")
        with mock.patch.object(routines.capabilities, "read_charging", return_value=reply) as read:
            for _ in range(2):
                self.assertIn("exige carregador", self.routines(require_charging=True)["refusal"])
            self.assertEqual(read.call_count, 1)
            self.now += base.MEASURE_TTL_S + 1
            self.routines(require_charging=True)
            self.assertEqual(read.call_count, 2)

    def test_abrir_nao_roda_rotina_nem_grava(self):
        before = tree(self.root)
        with mock.patch.object(routines, "_execute", side_effect=AssertionError("rodou")):
            found = self.service.snapshot()
        self.assertEqual(found["routines"]["status"], "ok")
        self.assertEqual(tree(self.root), before)

    def test_modulos_ligados_e_desligados(self):
        write(
            self.ctx.paths.config_dir / "modules.toml",
            "[modules]\nautomation = false\nai = false\npackages = false\n",
        )
        found = self.service.snapshot()
        off = [item["name"] for item in found["modules"]["items"] if not item["enabled"]]
        self.assertEqual(off, ["packages", "automation", "ai"])
        self.assertEqual(found["routines"]["status"], "off")
        self.assertFalse(found["policy"]["ai_enabled"])
        gates = {item["name"]: item for item in found["gates"]["items"]}
        self.assertEqual(
            [name for name, item in gates.items() if not item["enabled"]],
            ["Rodar a fila ao ligar o aparelho", "Instalar pacotes", "Limite de tempo das rotinas"],
        )
        self.assertIsNone(gates["Instalar pacotes"]["ok"])

    def test_config_invalida_vira_erro_e_nao_o_padrao(self):
        for name, modules in (("config.toml", "ok"), ("modules.toml", "error")):
            with self.subTest(name):
                path = write(self.ctx.paths.config_dir / name, "[modules]\nnada = 1\n")
                found = self.service.snapshot()
                for section in ("policy", "routines", "gates"):
                    self.assertEqual(found[section]["status"], "error", section)
                self.assertNotIn("limits", found["policy"])
                self.assertEqual(found["modules"]["status"], modules)
                self.assertEqual(found["platform"]["status"], "ok")
                path.unlink()


class CompatibilityTest(PanelCase):
    def use(self, **changes):
        self.ctx.platform = replace(self.ctx.platform, **changes)

    def gates(self):
        items = self.service.snapshot()["gates"]["items"]
        return {item["name"]: (item["ok"], item["detail"]) for item in items}

    def test_plataforma_e_a_detectada_e_o_que_faltou_e_nulo(self):
        self.use(machine="", android_release=None)
        found = self.service.snapshot()["platform"]
        self.assertEqual((found["system"], found["is_termux"]), ("Linux", False))
        self.assertEqual(found["python"], self.ctx.platform.python)
        for name in ("machine", "android_release", "android_sdk", "termux_version"):
            self.assertIsNone(found[name], name)

    def test_fora_do_termux_o_motivo_e_o_do_comando(self):
        found = self.gates()
        self.assertEqual(
            found["Rodar a fila ao ligar o aparelho"],
            (False, "início no boot só existe no Termux"),
        )
        self.assertEqual(found["Manter serviços de pé"], (False, "serviços só existem no Termux"))
        self.assertFalse(found["Instalar pacotes"][0])

    def test_no_termux_o_boot_depende_do_perfil_e_nada_e_gravado(self):
        self.use(is_termux=True, prefix=str(self.root / "usr"))  # sem termux-services
        ok, why = self.gates()["Rodar a fila ao ligar o aparelho"]
        self.assertFalse(ok)
        self.assertIn("perfil personal", why)
        write(self.ctx.paths.user_config, '[worker]\nprofile = "worker"\n')
        before = tree(self.root)
        found = self.gates()
        self.assertEqual(tree(self.root), before)
        self.assertEqual(
            found["Rodar a fila ao ligar o aparelho"],
            (True, "script do Termux:Boot: não instalado"),
        )
        ok, why = found["Manter serviços de pé"]
        self.assertFalse(ok)
        self.assertIn("pkg install termux-services", why)
        self.assertEqual(self.lines, [])

    def test_no_termux_nao_abre_conexao_com_o_sshd(self):
        self.use(is_termux=True)
        with mock.patch("ryx.host.sshd.run_checks", side_effect=AssertionError("conexão")):
            self.assertIn("Manter serviços de pé", self.gates())

    def test_instalar_pacotes_segue_a_mesma_condicao_do_comando(self):
        """O comando só confere depois do --apply, então a condição do painel é presa aqui."""
        args = mock.Mock(apply=True, yes=False, add=[])
        done = mock.Mock(returncode=0)
        for termux in (True, False):
            for pkg in ("/usr/bin/pkg", None):
                self.use(is_termux=termux)
                with (
                    self.subTest(termux=termux, pkg=pkg),
                    mock.patch("shutil.which", return_value=pkg),
                    mock.patch.object(packages, "package_status", return_value={"git": False}),
                    mock.patch.object(packages.subprocess, "run", return_value=done),
                ):
                    try:
                        packages._install(self.ctx, args)
                        accepted = True
                    except UserError:
                        accepted = False
                    self.assertEqual(packages_gate(self.ctx)[0], accepted)

    def test_sem_flock_e_sem_sigalrm_fica_bloqueado(self):
        with (
            mock.patch.object(gates.locks, "KERNEL_LOCK", False),
            mock.patch.object(gates, "signal", object()),
        ):
            found = self.gates()
        self.assertFalse(found["Limite de tempo das rotinas"][0])
        self.assertFalse(found["Trava da fila à prova de queda"][0])
        self.assertEqual(self.gates()["Trava da fila à prova de queda"][0], os.name == "posix")


class WaitingTest(PanelCase):
    def waiting(self):
        return self.service.snapshot()["mesh"]["waiting"]

    def test_sem_liberacao_ou_com_a_que_vale_nada_espera(self):
        self.add_peer()
        self.assertEqual(self.waiting(), [])
        mesh_tasks.grant(self.ctx.paths, PEER, "checksum")
        self.assertEqual(self.waiting(), [])

    def test_liberacao_que_caducou_espera_a_pessoa(self):
        self.add_peer(grants={"checksum": "0" * 64, "apagar-tudo": "0" * 64})
        self.queue.submit_remote(PEER, "a" * 32, "checksum", {"path": "a.txt"})
        self.queued()  # tarefa deste nó não conta
        gone, stale = self.waiting()
        self.assertEqual(
            (gone["kind"], gone["can_renew"], gone["queued"]), ("apagar-tudo", False, 0)
        )
        self.assertEqual(
            (stale["kind"], stale["can_renew"], stale["queued"]), ("checksum", True, 1)
        )
        self.assertEqual((stale["peer"], stale["name"]), (PEER, "bancada"))
        self.assertNotIn("0" * 64, json.dumps(stale))
        mesh_tasks.grant(self.ctx.paths, PEER, "checksum")
        self.assertEqual(self.waiting(), [])

    def test_fila_ilegivel_deixa_a_contagem_desconhecida(self):
        self.add_peer(grants={"checksum": "0" * 64})
        write(self.queue.path, "{")
        self.assertIsNone(self.waiting()[0]["queued"])

    def test_par_revogado_nao_espera_decisao(self):
        self.add_peer(state="REVOKED", grants={"checksum": "0" * 64})
        self.assertEqual(self.waiting(), [])

    def test_liberacoes_com_formato_errado_viram_erro(self):
        self.add_peer(grants=["checksum"])
        found = self.service.snapshot()["mesh"]
        self.assertEqual(found["status"], "error")
        self.assertIn("formato inválido", found["detail"])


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
        with mock.patch("ryx.ops.queue.decide", return_value=denied) as decide:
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
