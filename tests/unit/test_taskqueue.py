import hashlib
import json
import os
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

from ryx.core.locks import exclusive
from ryx.core.state import StateError
from ryx.work import taskqueue
from ryx.work.taskqueue import (
    CANCELLED,
    FAILED,
    QUEUED,
    RUNNING,
    SUCCEEDED,
    TaskError,
    TaskQueue,
)
from tests.helpers import write

T0 = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now = self.now + timedelta(seconds=seconds)


class QueueTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.config = self.root / "config"
        self.queue_file = self.root / "state" / "tasks.json"
        self.clock = Clock()
        self.payload = write(self.config / "config.toml", '[core]\nlog_level = "info"\n')

    def tearDown(self):
        self._tmp.cleanup()

    def queue(self, owner="proc-A"):
        return TaskQueue(self.queue_file, root=self.config, owner=owner, now=self.clock)

    def task_state(self, task_id):
        return self.queue().get(task_id)["state"]

    # ---- ciclo normal e persistência -----------------------------------------------------------

    def test_envio_fica_na_fila_e_sobrevive_a_reinicio(self):
        task = self.queue("proc-A").submit("checksum", {"path": "config.toml"})
        self.assertEqual(task["state"], QUEUED)
        reiniciada = self.queue("proc-B")  # objeto novo, como um processo novo
        self.assertEqual([t["id"] for t in reiniciada.list_tasks()], [task["id"]])
        self.assertEqual(reiniciada.get(task["id"])["state"], QUEUED)

    def test_run_calcula_sha256_e_registra_historico(self):
        task = self.queue().submit("checksum", {"path": "config.toml"})
        done = self.queue().run_pending()
        self.assertEqual([t["state"] for t in done], [SUCCEEDED])
        expected = hashlib.sha256(self.payload.read_bytes()).hexdigest()
        self.assertEqual(done[0]["result"]["sha256"], expected)
        self.assertEqual(done[0]["result"]["bytes"], self.payload.stat().st_size)
        steps = [(h["from"], h["to"]) for h in self.queue().get(task["id"])["history"]]
        self.assertEqual(
            steps,
            [
                ("CREATED", "VALIDATED"),
                ("VALIDATED", "QUEUED"),
                ("QUEUED", "RUNNING"),
                ("RUNNING", "SUCCEEDED"),
            ],
        )

    # ---- reinício no meio da execução (§7.3, fase 1) -------------------------------------------

    def test_processo_morre_no_meio_e_a_tarefa_e_concluida_depois(self):
        task = self.queue("proc-A").submit("checksum", {"path": "config.toml"})
        # Simula o processo A reivindicando a tarefa e morrendo antes de terminar.
        self.queue("proc-A")._claim(task["id"])
        self.assertEqual(self.task_state(task["id"]), RUNNING)

        self.clock.advance(61)  # passa do lease de 60 s
        recuperou = self.queue("proc-B").recover()
        self.assertEqual(recuperou, [task["id"]])
        self.assertEqual(self.task_state(task["id"]), QUEUED)

        done = self.queue("proc-B").run_pending()
        self.assertEqual(done[0]["state"], SUCCEEDED)
        self.assertEqual(done[0]["attempts"], 2)

    def test_lease_vivo_nao_e_tocado_pela_recuperacao(self):
        task = self.queue("proc-A").submit("checksum", {"path": "config.toml"})
        self.queue("proc-A")._claim(task["id"])
        self.clock.advance(10)  # dentro do lease
        self.assertEqual(self.queue("proc-B").recover(), [])
        self.assertEqual(self.task_state(task["id"]), RUNNING)

    def test_sem_tentativas_restantes_vira_failed(self):
        task = self.queue("proc-A").submit("checksum", {"path": "config.toml"})
        for owner in ("proc-A", "proc-B"):  # max_attempts = 2
            self.queue(owner)._claim(task["id"])
            self.clock.advance(61)
            self.queue("proc-C").recover()
        final = self.queue().get(task["id"])
        self.assertEqual(final["state"], FAILED)
        self.assertIn("limite de tentativas", final["error"])
        self.assertEqual(final["attempts"], 2)

    def test_resultado_depois_do_lease_e_descartado(self):
        task = self.queue("proc-A").submit("checksum", {"path": "config.toml"})
        claim = self.queue("proc-A")._claim(task["id"])
        self.clock.advance(61)  # o lease venceu enquanto a execução ainda rodava
        finished = self.queue("proc-A")._finish(
            task["id"], claim["attempts"], ("ok", {"sha256": "x"}, None)
        )
        self.assertEqual(finished["state"], FAILED)
        self.assertIn("resultado descartado", finished["error"])
        self.assertIsNone(finished["result"])

    def test_resultado_de_reivindicacao_recuperada_e_descartado(self):
        task = self.queue("proc-A").submit("checksum", {"path": "config.toml"})
        claim = self.queue("proc-A")._claim(task["id"])
        self.clock.advance(61)
        self.queue("proc-B").recover()  # outro processo tomou a tarefa de volta
        with self.assertRaisesRegex(TaskError, "reivindicação perdida"):
            self.queue("proc-A")._finish(
                task["id"], claim["attempts"], ("ok", {"sha256": "x"}, None)
            )
        self.assertEqual(self.task_state(task["id"]), QUEUED)

    # ---- entrega duplicada e concorrência ------------------------------------------------------

    def test_entrega_duplicada_nao_executa_de_novo(self):
        task = self.queue().submit("checksum", {"path": "config.toml"})
        primeira = self.queue().run_one(task["id"])
        segunda = self.queue().run_one(task["id"])
        self.assertEqual(primeira["state"], SUCCEEDED)
        self.assertEqual(segunda["state"], SUCCEEDED)
        self.assertEqual(segunda["attempts"], 1)

    def test_tarefa_ja_cancelada_nao_roda(self):
        task = self.queue().submit("checksum", {"path": "config.toml"})
        self.queue().cancel(task["id"])
        with self.assertRaisesRegex(TaskError, "não está na fila"):
            self.queue().run_one(task["id"])

    def test_lock_ocupado_recusa_alteracao_sem_corromper(self):
        self.queue().submit("checksum", {"path": "config.toml"})
        antes = self.queue_file.read_text(encoding="utf-8")
        lock = exclusive(self.queue_file.parent / "tasks.lock")
        with lock, self.assertRaisesRegex(TaskError, "outra operação"):
            self.queue().submit("checksum", {"path": "config.toml"})
        self.assertEqual(self.queue_file.read_text(encoding="utf-8"), antes)

    def test_lock_e_liberado_ao_terminar(self):
        self.queue().submit("checksum", {"path": "config.toml"})
        with exclusive(self.queue_file.parent / "tasks.lock"):
            pass

    def test_arquivo_de_trava_que_sobrou_nao_para_a_fila(self):
        """Era o defeito: morto pelo sinal 9, o ryx deixava a trava e a fila nunca mais andava."""
        write(self.queue_file.parent / "tasks.lock", "123")
        self.assertEqual(self.queue().submit("checksum", {"path": "config.toml"})["state"], QUEUED)

    def interrupted(self, attempts=2):
        def stop(_root, _args):
            raise KeyboardInterrupt

        real = taskqueue.KINDS["checksum"]
        kind = replace(real, execute=stop, max_attempts=attempts)
        task = self.queue().submit("checksum", {"path": "config.toml"})
        with mock.patch.dict(taskqueue.KINDS, {"checksum": kind}):
            with self.assertRaises(KeyboardInterrupt):
                self.queue().run_pending()
        return self.queue().get(task["id"])

    def test_interrupcao_devolve_a_tarefa_na_hora(self):
        task = self.interrupted()
        self.assertEqual((task["state"], task["owner"], task["attempts"]), (QUEUED, None, 1))
        self.assertIn("interrompida", task["error"])
        (done,) = self.queue().run_pending()
        self.assertEqual(done["state"], SUCCEEDED)

    def test_interrupcao_depois_do_prazo_tambem_volta_para_a_fila(self):
        def stop(_root, _args):
            self.clock.advance(3600)  # o aparelho dormiu no meio da tarefa
            raise KeyboardInterrupt

        for attempts, state in ((2, QUEUED), (1, taskqueue.FAILED)):
            kind = replace(taskqueue.KINDS["checksum"], execute=stop, max_attempts=attempts)
            with self.subTest(attempts), mock.patch.dict(taskqueue.KINDS, {"checksum": kind}):
                task = self.queue().submit("checksum", {"path": "config.toml"})
                with self.assertRaises(KeyboardInterrupt):
                    self.queue().run_one(task["id"])
                self.assertEqual(self.queue().get(task["id"])["state"], state)

    def test_interrupcao_sem_conseguir_gravar_continua_interrompendo(self):
        busy = mock.patch.object(taskqueue.TaskQueue, "_finish", side_effect=TaskError("ocupada"))
        with busy:
            self.assertEqual(self.interrupted()["state"], RUNNING)  # o lease recupera depois

    def test_interrupcao_ao_gravar_o_resultado_nao_prende_a_tarefa(self):
        """O sinal chega com a tarefa pronta e a trava ocupada por outro processo."""
        task = self.queue().submit("checksum", {"path": "config.toml"})
        real, calls = taskqueue.TaskQueue._finish, []

        def finish(*args):
            calls.append(1)
            if len(calls) == 1:
                raise KeyboardInterrupt
            return real(*args)

        with mock.patch.object(taskqueue.TaskQueue, "_finish", finish):
            with self.assertRaises(KeyboardInterrupt):
                self.queue().run_one(task["id"])
        done = self.queue().get(task["id"])
        self.assertEqual((done["state"], done["attempts"]), (SUCCEEDED, 1))

    def test_trava_ocupada_por_um_instante_nao_joga_fora_o_resultado(self):
        task = self.queue().submit("checksum", {"path": "config.toml"})
        real = taskqueue.KINDS["checksum"]
        held, release = threading.Event(), threading.Event()

        def hold():
            with exclusive(self.queue_file.parent / "tasks.lock"):
                held.set()
                release.wait(5)

        other = threading.Thread(target=hold)

        def execute(root, args):
            other.start()
            held.wait(5)
            threading.Timer(0.2, release.set).start()
            return real.execute(root, args)

        with mock.patch.dict(taskqueue.KINDS, {"checksum": replace(real, execute=execute)}):
            done = self.queue().run_one(task["id"])
        other.join(5)
        self.assertEqual((done["state"], done["attempts"]), (SUCCEEDED, 1))

    def test_trava_ocupada_por_um_instante_nao_pula_a_tarefa(self):
        task = self.queue().submit("checksum", {"path": "config.toml"})
        queue, held, release = self.queue(), threading.Event(), threading.Event()

        def hold():
            with exclusive(self.queue_file.parent / "tasks.lock"):
                held.set()
                release.wait(5)

        other = threading.Thread(target=hold)

        def list_tasks(real=queue.list_tasks):
            found = real()
            other.start()  # outro processo grava entre a listagem e a reivindicação
            held.wait(5)
            threading.Timer(0.2, release.set).start()
            return found

        with mock.patch.object(queue, "list_tasks", list_tasks):
            done = queue.run_pending()
        other.join(5)
        self.assertEqual([(t["id"], t["state"]) for t in done], [(task["id"], SUCCEEDED)])

    def test_trava_presa_demais_para_com_erro_em_vez_de_pular(self):
        self.queue().submit("checksum", {"path": "config.toml"})
        queue = self.queue()
        busy = mock.patch.object(queue, "run_one", side_effect=taskqueue.TaskBusy("presa"))
        with busy, self.assertRaises(taskqueue.TaskBusy):
            queue.run_pending()

    def test_tarefa_morta_e_vencida_nao_ocupa_vaga(self):
        task = self.queue().submit("checksum", {"path": "config.toml"})
        self.queue()._claim(task["id"])  # e o processo morre aqui
        other = self.queue().submit("checksum", {"path": "config.toml"})
        self.assertEqual(self.queue().open_count(), 2)
        self.assertEqual(self.queue().open_count(except_id=other["id"]), 1)
        self.clock.advance(61)
        self.assertEqual(self.queue().open_count(), 1)
        # Descontar a própria morta não pode tirar a vaga de outra da conta.
        self.assertEqual(self.queue().open_count(except_id=task["id"]), 1)

    # ---- relógio, disco e conteúdo estranho ----------------------------------------------------

    def test_relogio_que_volta_nao_prende_a_tarefa(self):
        task = self.queue("morto").submit("checksum", {"path": "config.toml"})
        self.queue("morto")._claim(task["id"])
        self.clock.advance(-30)  # ajuste pequeno: o dono pode estar vivo
        self.assertEqual(self.queue().recover(), [])
        self.clock.advance(-365 * 86400)
        self.assertEqual(self.queue().recover(), [task["id"]])
        self.assertEqual(self.queue().run_pending()[0]["state"], SUCCEEDED)

    def test_relogio_que_volta_nao_apaga_a_chave_do_pedido_mais_novo(self):
        with mock.patch.object(taskqueue, "REMOTE_HISTORY", 2):
            for key in ("k1", "k2", "k3", "k4"):
                self.clock.advance(-3600)
                task = self.queue().submit_remote("par", key, "checksum", {"path": "config.toml"})
                self.queue().run_one(task["id"])
        kept = {t["origin"]["key"] for t in self.queue().list_tasks()}
        self.assertEqual(kept, {"k3", "k4"})

    def test_disco_cheio_ao_gravar_o_resultado_repete_depois_do_prazo(self):
        task = self.queue().submit("checksum", {"path": "config.toml"})
        real, saves = taskqueue.save_state, []

        def save(path, data):
            saves.append(1)
            if len(saves) == 2:  # 1: reivindicação; 2: resultado
                raise OSError(28, "sem espaço")
            real(path, data)

        with mock.patch.object(taskqueue, "save_state", save), self.assertRaises(OSError):
            self.queue().run_one(task["id"])
        self.assertEqual(self.task_state(task["id"]), RUNNING)
        self.assertEqual(self.queue().run_pending(), [])
        self.clock.advance(61)
        (done,) = self.queue().run_pending()
        self.assertEqual((done["state"], done["attempts"]), (SUCCEEDED, 2))

    def test_tipo_que_este_ryx_nao_conhece_nao_para_as_outras(self):
        strange = self.queue().submit("checksum", {"path": "config.toml"})
        good = self.queue().submit("checksum", {"path": "config.toml"})
        data = json.loads(self.queue_file.read_text(encoding="utf-8"))
        data["tasks"][0]["kind"] = "do-futuro"
        self.queue_file.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual([t["id"] for t in self.queue().run_pending()], [good["id"]])
        self.assertEqual(self.task_state(strange["id"]), QUEUED)

    def test_tarefa_estragada_falha_e_nao_para_as_outras(self):
        ids = [self.queue().submit("checksum", {"path": "config.toml"})["id"] for _ in range(2)]
        data = json.loads(self.queue_file.read_text(encoding="utf-8"))
        data["tasks"][0]["args"] = {}
        self.queue_file.write_text(json.dumps(data), encoding="utf-8")
        self.queue().run_pending()
        self.assertEqual([self.task_state(i) for i in ids], [FAILED, SUCCEEDED])
        self.assertEqual(self.queue().get(ids[0])["error"], "erro interno (KeyError)")

    def test_historico_ou_resultado_de_outro_tipo_e_recusado(self):
        self.queue().submit("checksum", {"path": "config.toml"})
        good = self.queue_file.read_text(encoding="utf-8")
        step = {"at": "x", "from": "x", "to": "x"}
        for name, value in (("history", ["x"]), ("history", [step]), ("result", ["x"])):
            with self.subTest(name=name, value=value):
                data = json.loads(good)
                data["tasks"][0][name] = value
                self.queue_file.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(StateError, "lista de tarefas inválida"):
                    self.queue().list_tasks()

    def test_fila_truncada_ou_com_campo_estragado_e_erro_claro_e_fica_intacta(self):
        task = self.queue().submit_remote("par", "k", "checksum", {"path": "config.toml"})
        self.queue()._claim(task["id"])
        text = self.queue_file.read_text(encoding="utf-8")
        broken = [text[: len(text) // 2], ""]
        changes = {
            "kind": None, "args": [], "attempts": "1", "max_attempts": None, "history": None,
            "lease_until": "ontem", "updated_at": "2026-12-14T10:00:00", "created_at": 3,
            "origin": {"peer": "par"},
        }  # fmt: skip
        for name, value in changes.items():
            data = json.loads(text)
            data["tasks"][0][name] = value
            broken.append(json.dumps(data))
        for content in broken:
            with self.subTest(content=content[-200:]):
                self.queue_file.write_text(content, encoding="utf-8")
                with self.assertRaises(StateError):
                    self.queue().run_pending()
                with self.assertRaises(StateError):
                    self.queue().submit("checksum", {"path": "config.toml"})
                self.assertEqual(self.queue_file.read_text(encoding="utf-8"), content)

    # ---- máquina de estados --------------------------------------------------------------------

    def test_transicao_invalida_e_recusada(self):
        task = self.queue().submit("checksum", {"path": "config.toml"})
        self.queue().run_one(task["id"])
        with self.assertRaisesRegex(TaskError, "transição inválida: SUCCEEDED → RUNNING"):
            taskqueue._move(self.queue().get(task["id"]), RUNNING, T0, "tentativa de volta")

    def test_cancelar_so_quando_esta_na_fila(self):
        task = self.queue().submit("checksum", {"path": "config.toml"})
        self.assertEqual(self.queue().cancel(task["id"])["state"], CANCELLED)
        with self.assertRaisesRegex(TaskError, "só cancela tarefa na fila"):
            self.queue().cancel(task["id"])
        self.assertEqual(self.queue().run_pending(), [])

    # ---- validação e fronteira de arquivo (§10.3) ----------------------------------------------

    def test_caminho_fora_da_raiz_e_recusado_no_envio(self):
        for raw in ("../segredo", "/etc/passwd", "a\\b", "", "sub/../../x", "C:x", 7):
            with self.subTest(raw=raw):
                task = self.queue().submit("checksum", {"path": raw})
                self.assertEqual(task["state"], FAILED)
                self.assertTrue(task["error"])

    def test_envio_recusado_fica_registrado_como_failed(self):
        task = self.queue().submit("checksum", {"path": "../x"})
        self.assertEqual(self.queue().get(task["id"])["state"], FAILED)
        self.assertEqual(self.queue().run_pending(), [])

    def test_symlink_criado_depois_do_envio_e_recusado_na_execucao(self):
        outside = self.root / "fora.txt"
        outside.write_text("segredo", encoding="utf-8")
        link = self.config / "link.txt"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("sem permissão para criar link simbólico neste sistema")
        task = self.queue().submit("checksum", {"path": "link.txt"})
        self.assertEqual(task["state"], QUEUED)
        done = self.queue().run_pending()
        self.assertEqual(done[0]["state"], FAILED)
        self.assertIn("fora da raiz permitida", done[0]["error"])
        self.assertNotIn("sha256", done[0]["result"] or {})

    @unittest.skipUnless(hasattr(os, "mkfifo"), "sem FIFO")
    def test_arquivo_trocado_depois_da_conferencia_nao_trava_nem_escapa(self):
        secret = write(self.root / "segredo", "x")
        target = self.config / "alvo"

        def fifo():
            os.mkfifo(target)

        def link():
            target.symlink_to(secret)

        for swap, text in ((fifo, "arquivo comum"), (link, "erro de leitura")):
            with self.subTest(swap=swap.__name__):
                write(target, "bom")
                real = taskqueue._open_regular

                def opened(path, swap=swap, real=real):
                    target.unlink()
                    swap()
                    return real(path)

                task = self.queue().submit("checksum", {"path": "alvo"})
                with mock.patch.object(taskqueue, "_open_regular", opened):
                    done = self.queue().run_one(task["id"])
                target.unlink()
                self.assertEqual(done["state"], FAILED)
                self.assertIn(text, done["error"])

    def test_link_em_circulo_falha_de_vez(self):
        (self.config / "volta").symlink_to("volta")
        task = self.queue().submit("checksum", {"path": "volta"})
        self.assertEqual(self.queue().run_one(task["id"])["state"], FAILED)

    def test_arquivo_inexistente_falha_sem_nova_tentativa(self):
        task = self.queue().submit("checksum", {"path": "nao-existe.toml"})
        done = self.queue().run_pending()
        self.assertEqual(done[0]["state"], FAILED)
        self.assertEqual(done[0]["attempts"], 1)
        self.assertEqual(self.queue().get(task["id"])["state"], FAILED)

    def test_arquivo_grande_demais_e_recusado(self):
        with mock.patch.object(taskqueue, "MAX_CHECKSUM_BYTES", 10):
            self.queue().submit("checksum", {"path": "config.toml"})
            done = self.queue().run_pending()
        self.assertEqual(done[0]["state"], FAILED)
        self.assertIn("maior que", done[0]["error"])

    def test_erro_de_leitura_transitorio_volta_para_fila_e_depois_conclui(self):
        real = taskqueue.KINDS["checksum"]
        chamadas = {"n": 0}

        def instavel(root, args):
            chamadas["n"] += 1
            if chamadas["n"] == 1:
                raise OSError(5, "entrada/saída")
            return real.execute(root, args)

        falsa = taskqueue.Kind("checksum", 2, 60, real.check_args, instavel)
        with mock.patch.dict(taskqueue.KINDS, {"checksum": falsa}):
            task = self.queue().submit("checksum", {"path": "config.toml"})
            primeira = self.queue().run_one(task["id"])
            self.assertEqual(primeira["state"], QUEUED)
            self.assertIn("erro de leitura", primeira["error"])
            segunda = self.queue().run_one(task["id"])
        self.assertEqual(segunda["state"], SUCCEEDED)
        self.assertEqual(segunda["attempts"], 2)

    def test_tipo_desconhecido_e_erro(self):
        with self.assertRaisesRegex(TaskError, "tipo de tarefa desconhecido"):
            self.queue().submit("rm -rf", {"path": "config.toml"})

    def test_tarefa_inexistente_e_erro(self):
        with self.assertRaisesRegex(TaskError, "tarefa não encontrada"):
            self.queue().get("naoexiste")

    # ---- armazenamento corrompido --------------------------------------------------------------

    def test_fila_corrompida_e_erro_claro_nao_traceback(self):
        self.queue_file.parent.mkdir(parents=True)
        self.queue_file.write_text("{isto não é json", encoding="utf-8")
        with self.assertRaisesRegex(StateError, "fila ilegível"):
            self.queue().list_tasks()

    def test_fila_de_versao_mais_nova_e_recusada(self):
        self.queue_file.parent.mkdir(parents=True)
        self.queue_file.write_text(json.dumps({"version": 99, "tasks": []}), encoding="utf-8")
        with self.assertRaisesRegex(StateError, "mais nova"):
            self.queue().list_tasks()

    def test_fila_com_estado_desconhecido_e_recusada(self):
        self.queue_file.parent.mkdir(parents=True)
        bad = {"version": 1, "tasks": [{"id": "x", "state": "EXPLODIU"}]}
        self.queue_file.write_text(json.dumps(bad), encoding="utf-8")
        with self.assertRaisesRegex(StateError, "lista de tarefas inválida"):
            self.queue().list_tasks()

    def test_fila_ausente_e_vazia(self):
        self.assertEqual(self.queue().list_tasks(), [])


if __name__ == "__main__":
    unittest.main()
