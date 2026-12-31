"""A tela cheia sem terminal: o que ela mostra, para onde a tecla leva e o que ela confirma."""

from __future__ import annotations

import re
import tempfile
import unittest
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ryx.ai import accounts, agents, duty
from ryx.core.outcome import UserError
from ryx.dashboard.service import Service
from ryx.dashboard.service.actions import ACTIONS
from ryx.host import files
from ryx.network.mesh_tasks import open_queue
from ryx.shop import store
from ryx.terminal import screen_views as views
from ryx.terminal.screen import Screen
from ryx.terminal.screen_bits import ago, number, size
from ryx.terminal.screen_map import FIND, GROUPS, LOG, NAMES, TABS, TALK
from ryx.terminal.term import Event, width
from ryx.work.taskqueue import QUEUED
from tests.helpers import make_ctx, write

NOW = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
SIZES = ((28, 10), (50, 40), (80, 24), (130, 44))


def service(name: str, state: str = "RUNNING", enabled: bool = True) -> dict[str, Any]:
    return {"name": name, "state": state, "enabled": enabled, "managed": False, "pid": 1,
            "seconds": 90, "detail": "", "warnings": {}}  # fmt: skip


SERVER = {
    "status": "ok", "supported": True, "installed": True, "supervisor": True,
    "services": [service("sshd"), service("proxy", "FAILING"), service("cron", "STOPPED", False)],
    "uptime_s": 4000, "load_percent": None, "cores": 8, "disk_total_mb": 1000, "boot": True,
    "address": "192.168.0.9", "user": "u0", "ssh_port": 8022, "tip": None,
    "mobile_only": False,
}  # fmt: skip
PEER = {"id": "ryx-a1", "name": "moto\x1b[2J", "state": "AUTHORIZED", "fingerprint": "x",
        "address": "192.168.0.8:8022", "presence": "ONLINE", "seen_seconds_ago": 5,
        "grants": ["checksum"]}  # fmt: skip


class FakeService(Service):
    """Serviço de verdade, com servidor e mesh de mentira: o Windows não tem runit."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.orders: list[tuple[str, str, str | None]] = []

    def snapshot(self) -> dict[str, Any]:
        found = super().snapshot()
        mesh = {"status": "ok", "node_id": "ryx-me", "fingerprint": "f", "waiting": []}
        return {**found, "server": SERVER, "mesh": {**mesh, "peers": [PEER]}}

    def service_action(self, name: str, action: str, plan: str | None) -> dict[str, Any]:
        self.orders.append((name, action, plan))
        if plan == "velho":
            raise UserError("o serviço mudou depois da simulação: nada foi feito")
        return {"applied": plan is not None, "plan": "abc", "lines": [f"{action} {name}"],
                "warning": None}  # fmt: skip

    def store_state(self) -> dict[str, Any]:
        """A vitrine fora do Termux, mesmo quando o teste roda num celular cheio de apps."""
        found = store.overview(None, {})
        return {"items": found, "kits": store.kits(None), "ready": False}

    def service_log(self, name: str) -> dict[str, Any]:
        return {"exists": True, "lines": [f"linha de {name}"]}


class ScreenCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ctx, _ = make_ctx(Path(folder.name))
        write(self.ctx.paths.config_dir / "config.toml", "")
        env = {"HOME": str(self.ctx.paths.home), "RYX_HOME": str(self.ctx.paths.config_dir.parent)}
        self.service = FakeService(self.ctx, env)
        self.addCleanup(self.service.close)
        self.time = 0.0
        self.screen = Screen(
            self.service, spawn=lambda work: work(), clock=lambda: self.time, now=lambda: NOW
        )
        self.wait()

    def wait(self) -> None:
        self.screen.tick()
        self.screen.tick()

    def text(self, columns: int = 50, rows: int = 60) -> str:
        frame = self.screen.paint(columns, rows)
        return "\n".join("".join(span.text for span in line) for line in frame)

    def press(self, *names: str) -> None:
        for name in names:
            self.screen.handle(Event("key", name))
            self.wait()
            self.screen.paint(50, 60)

    def tap(self, label: str, columns: int = 50, rows: int = 60) -> None:
        """Toca no primeiro lugar da tela com esse texto."""
        for row, line in enumerate(self.text(columns, rows).split("\n")):
            if label in line:
                column = width(line[: line.index(label)])
                self.screen.handle(Event("tap", row=row, column=column))
                self.wait()
                return
        self.fail(f"{label!r} não está na tela")


class PaintTest(ScreenCase):
    def test_toda_secao_cabe_em_todo_tamanho(self) -> None:
        for tab in range(len(TABS)):
            self.screen.go(tab)
            self.wait()
            for columns, rows in SIZES:
                with self.subTest(tab=TABS[tab][0], columns=columns, rows=rows):
                    frame = self.screen.paint(columns, rows)
                    self.assertEqual(len(frame), rows)
                    for line in frame:
                        self.assertEqual(sum(width(span.text) for span in line), columns)

    def test_tela_minuscula_pede_espaco(self) -> None:
        self.assertIn("Aumente", self.text(20, 5))

    def test_nome_de_fora_nao_manda_no_terminal(self) -> None:
        self.screen.go(NAMES.index("Aparelhos"))
        self.assertNotIn("\x1b", self.text())
        self.assertIn("moto", self.text())

    def test_antes_da_primeira_medida_nao_inventa(self) -> None:
        self.screen.state, self.screen.pulse = {}, {}
        self.assertIn("Medindo este aparelho", self.text())

    def test_medida_que_falta_aparece_como_desconhecida(self) -> None:
        node = self.screen.state["node"]  # a máquina do teste pode ter todas as medidas
        self.screen.state["node"] = {**node, "mobile": True, "battery_percent": None}
        self.assertIn("desconhecido", self.text(rows=120))

    def test_so_com_dados_moveis_pede_o_wifi_em_vez_de_dar_endereco(self) -> None:
        self.assertIn("ssh -p 8022 u0@192.168.0.9", self.text())
        only_mobile = {**SERVER, "address": None, "mobile_only": True}
        self.screen.state["server"] = only_mobile
        self.assertIn("Ligue o Wi-Fi", self.text())
        self.assertNotIn("ssh -p", self.text())

    def test_servico_caindo_vem_primeiro(self) -> None:
        self.screen.go(1)
        text = self.text()
        self.assertLess(text.index("proxy"), text.index("sshd"))

    def test_modulo_desligado_diz_o_motivo(self) -> None:
        self.screen.state["tasks"] = {"status": "off", "detail": "módulo tasks desligado"}
        self.screen.go(NAMES.index("Tarefas"))
        self.assertIn("módulo tasks desligado", self.text())

    def test_numeros_em_portugues(self) -> None:
        self.assertEqual(number(1234.5, 1), "1.234,5")
        self.assertEqual(number(200, 1), "200")
        self.assertEqual(size(2048), "2 GB")
        self.assertEqual(ago("nada", NOW), "data desconhecida")


class MoveTest(ScreenCase):
    def test_numero_tab_e_toque_trocam_de_secao(self) -> None:
        self.screen.handle(Event("text", "4"))
        self.assertEqual(self.screen.tab, 3)
        self.press("tab")
        self.assertEqual(self.screen.tab, 4)
        self.tap("Sistema")
        self.tap("Registro")
        self.assertEqual(self.screen.tab, LOG)
        self.screen.handle(Event("text", "0"))
        self.assertEqual(self.screen.tab, 9)

    def test_seta_desce_e_a_tela_acompanha(self) -> None:
        self.screen.go(FIND)
        self.wait()
        self.screen.paint(50, 20)
        for _ in range(12):
            self.screen.handle(Event("key", "down"))
            self.screen.paint(50, 20)
        lit = [
            span for line in self.screen.paint(50, 20) for span in line if span.ground == "accent"
        ]
        self.assertTrue(lit)
        self.assertGreater(self.screen._scroll[f"tab:{FIND}"], 0)

    def test_barra_abre_a_busca_de_acoes(self) -> None:
        self.screen.handle(Event("text", "/"))
        self.wait()
        for char in "diagn":
            self.screen.handle(Event("text", char))
        text = self.text()
        self.assertIn("Diagnóstico completo", text)
        self.assertNotIn("Fazer backup", text)

    def test_no_celular_o_toque_volta_ao_teclado_enquanto_escreve(self) -> None:
        self.screen.local_touch = True
        self.assertTrue(self.screen.touch)
        self.screen.typing = "chat"
        self.assertFalse(self.screen.touch)
        self.press("escape")
        self.assertTrue(self.screen.touch)

    def test_texto_colado_sem_campo_nao_aperta_atalho(self) -> None:
        self.screen.handle(Event("text", "zq"))
        self.assertFalse(self.screen.done)


class OrderTest(ScreenCase):
    def open_stop(self) -> None:
        self.screen.go(1)
        self.tap("sshd")
        self.tap("Parar")

    def test_ordem_simula_e_so_faz_com_o_segundo_toque(self) -> None:
        self.open_stop()
        self.assertEqual(self.service.orders, [("sshd", "stop", None)])
        self.assertIn("Nada foi feito ainda", self.text())
        self.tap("Fazer agora")
        self.assertEqual(self.service.orders[-1], ("sshd", "stop", "abc"))

    def test_enter_repetido_nao_confirma(self) -> None:
        self.open_stop()
        self.press("enter", "enter", "enter")
        self.assertNotIn("abc", [plan for _name, _action, plan in self.service.orders])

    def test_recusa_aparece_na_tela(self) -> None:
        self.screen._ask("Parar x", lambda _p: self.service.service_action("x", "stop", "velho"),
                         lambda: None)  # fmt: skip
        self.wait()
        self.assertIn("Não deu certo", self.text())

    def test_cancelar_tarefa_de_verdade(self) -> None:
        queue = open_queue(self.ctx.paths)
        task_id = queue.submit("checksum", {"path": "config.toml"})["id"]
        self.screen.refresh()
        self.wait()
        self.screen.go(NAMES.index("Tarefas"))
        self.tap("checksum")
        self.tap("Cancelar")
        self.assertEqual(open_queue(self.ctx.paths).get(task_id)["state"], QUEUED)
        self.tap("Fazer agora")
        self.assertEqual(open_queue(self.ctx.paths).get(task_id)["state"], "CANCELLED")


class ActionTest(ScreenCase):
    def finish(self, wanted: Callable[[], bool]) -> None:
        import time

        end = time.monotonic() + 40
        while not wanted() and time.monotonic() < end:
            time.sleep(0.05)
            self.time += 1
            self.screen.tick()
        self.assertTrue(wanted())

    def test_backup_simula_espera_e_grava(self) -> None:
        self.screen.open_action("backup.create")
        self.wait()
        act = self.screen._acts[-1]
        self.finish(lambda: act.planned)
        folder = self.ctx.paths.backup_dir
        self.assertEqual(list(folder.glob("*.tar.gz")) if folder.exists() else [], [])
        self.screen.paint(50, 60)
        self.assertEqual(self.screen._focus, "stay")
        self.tap("Fazer agora")
        self.finish(lambda: bool(act.job) and act.job["mode"] == "apply" and not act.planned
                    and act.job["state"] != "RUNNING")  # fmt: skip
        self.assertEqual(act.job and act.job["state"], "DONE")
        self.assertEqual(len(list(folder.glob("*.tar.gz"))), 1)

    def test_formulario_exige_escolha(self) -> None:
        self.screen.open_action("tasks.submit")
        self.tap("Simular")
        self.assertIn("Escolha: tipo", self.text())
        self.assertIsNone(self.screen._acts[-1].job)

    def test_sair_com_gravacao_no_meio_pergunta_antes(self) -> None:
        self.screen.open_action("backup.create")
        self.screen._acts[-1].job = {"id": "x", "mode": "apply", "state": "RUNNING"}
        self.screen.handle(Event("text", "q"))
        self.assertFalse(self.screen.done)
        self.screen.handle(Event("text", "q"))
        self.assertTrue(self.screen.done)


class HubTest(ScreenCase):
    def open(self, name: str) -> None:
        self.screen.go(NAMES.index(name))
        self.wait()

    def test_loja_busca_abre_o_app_e_nao_instala_sem_o_segundo_toque(self) -> None:
        self.open("Loja")
        self.assertIn("Só a vitrine", self.text())
        self.tap("buscar app")
        for char in "syncthing":
            self.screen.handle(Event("text", char))
        self.assertIn("Syncthing", self.text())
        self.assertNotIn("Ollama", self.text())
        self.press("escape")
        self.tap("Syncthing")
        self.assertIn("Fala com os seus outros aparelhos", self.text())
        self.tap("Instalar")
        self.assertEqual(self.screen._acts[-1].given, {"app": "syncthing"})
        self.assertNotEqual((self.screen._acts[-1].job or {}).get("mode"), "apply")

    def test_agente_pronto_leva_o_nome_mas_deixa_mudar(self) -> None:
        self.open("Agentes")
        self.assertIn("Nenhum agente ainda", self.text())
        self.tap("Vigia do servidor")
        act = self.screen._acts[-1]
        self.assertEqual(act.given, {"template": "vigia", "allow": "nao"})
        self.assertEqual(self.screen.texts["form:name"], "vigia")
        self.assertIn("Quem responde", self.text(rows=100))

    def test_agente_do_zero_so_pede_o_que_e_obrigatorio(self) -> None:
        self.open("Agentes")
        self.tap("Criar do meu jeito")
        text = self.text(rows=120)
        self.assertIn("O pedido", text)
        self.assertNotIn("Guardar as respostas", text)
        act = self.screen._acts[-1]
        self.assertEqual(act.given, {"allow": "nao"})
        self.screen.texts |= {"form:name": "meu", "form:task": "diga oi"}
        self.tap("○ Modelo", rows=120)
        self.tap("Mais opções", rows=120)
        self.assertIn("Guardar as respostas", self.text(rows=300))
        self.tap("○ 1 hora", rows=300)
        self.tap("● 1 hora", rows=300)
        self.assertNotIn("every", act.given)
        self.tap("Simular", rows=300)
        self.assertEqual(act.error, "")
        self.assertEqual((act.given["name"], act.given["task"]), ("meu", "diga oi"))

    def test_todo_botao_da_tela_e_uma_acao_que_existe(self) -> None:
        source = Path(views.__file__).parent
        used = set()
        for name in ("screen.py", "screen_views.py", "screen_hub.py", "screen_more.py"):
            text = (source / name).read_text(encoding="utf-8")
            used |= set(re.findall(r'(?:doing|open_action)\(\s*"([^"]+)"', text))
            used |= set(re.findall(r'\("([a-z]+(?:\.[a-z]+)+)", "', text))
        self.assertGreater(len(used), 30)
        self.assertEqual(used - set(ACTIONS), set())

    def test_respostas_do_agente_aparecem_sem_mandar_no_terminal(self) -> None:
        agents.add(self.ctx.paths, agents.make("vigia", "llama", 60, task="oi", heavy=True))
        duty._note(self.ctx.paths, "vigia", True, "linha 1\nlinha \x1b[2J2", 1.0, "grok")
        self.open("Agentes")
        self.assertIn("linha 1", self.text())
        self.tap("vigia")
        self.assertIn("Rodar agora", self.text())
        self.assertNotIn("\x1b", self.text())

    def test_grupos_cobrem_todas_as_secoes_na_ordem(self) -> None:
        self.assertEqual(sum(count for _name, count in GROUPS), len(TABS))
        for name in ("Contas", "Agentes", "Bots", "Conversa"):
            self.tap(" IA ")
            self.tap(f" {name} ")
            self.assertEqual(NAMES[self.screen.tab], name)

    def test_arquivos_abre_pasta_le_texto_apaga_e_devolve(self) -> None:
        paths = self.ctx.paths
        files.make_folder(paths, "arquivos", "casa")
        files.save_text(paths, "arquivos", "casa/nota.txt", "linha 1\x1b[2J\nlinha 2", "")
        self.open("Arquivos")
        self.tap("casa")
        self.tap("nota.txt")
        self.assertIn("linha 2", self.text())
        self.assertNotIn("\x1b", self.text())
        self.tap("Pôr na lixeira")
        self.wait()
        self.assertEqual(files.listing(paths, "arquivos", "casa")["items"], [])
        self.tap("Devolver")
        self.wait()
        self.assertEqual(files.read_text(paths, "arquivos", "casa/nota.txt")["size"], 19)

    def test_pasta_que_ficou_para_tras_nao_troca_a_aberta(self) -> None:
        self.open("Arquivos")
        self.screen.open_folder("arquivos", "nao-existe")
        self.screen.open_folder("arquivos", "")
        self.wait()
        self.assertEqual(self.screen.hub["folder"]["path"], "")
        self.assertEqual(self.screen.hub["folder"]["status"], "ok")

    def test_contas_mostram_o_uso_e_como_entrar(self) -> None:
        paths = self.ctx.paths
        accounts.save(paths, accounts.Account("casa", "outro", "http://127.0.0.1:9/v1", "", "mini"))
        self.open("Contas")
        text = self.text(rows=200)
        self.assertIn("0 de 100 perguntas hoje", text)
        self.assertIn("ryx accounts login openrouter --apply --yes", text.replace("\n", " "))
        self.tap("Conversar", rows=200)
        self.assertEqual((self.screen.tab, self.screen.chosen), (TALK, "conta:casa"))

    def test_bots_mostram_o_que_falta(self) -> None:
        self.open("Bots")
        self.assertIn("ryx bot setup", self.text())
        self.assertIn("ryx ai grok-set", self.text())


class TalkTest(ScreenCase):
    def test_pergunta_vai_e_a_resposta_volta(self) -> None:
        import time

        self.screen.go(TALK)
        self.screen.paint(50, 40)
        self.tap("Escreva aqui", rows=40)
        for char in "checksum config.toml":
            self.screen.handle(Event("text", char))
        self.press("enter")
        end = time.monotonic() + 10
        while len(self.screen.chat["messages"]) < 2 and time.monotonic() < end:
            time.sleep(0.02)
            self.time += 1
            self.screen.tick()
        self.assertEqual(self.screen.chat["messages"][-1]["role"], "assistant")
        self.assertIn("checksum", self.text())

    def test_quem_falta_configurar_nao_recebe_pergunta(self) -> None:
        self.screen.go(TALK)
        self.screen.chosen = "llama"
        self.screen.texts["chat"] = "oi"
        self.screen.send()
        self.wait()
        self.assertEqual(self.screen.chat["messages"], [])
        self.assertIn("não está pronto", self.text())


if __name__ == "__main__":
    unittest.main()
