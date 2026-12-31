import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from ryx.core import state
from ryx.core.locks import exclusive
from ryx.core.state import (
    STATE_VERSION,
    StateError,
    empty_state,
    load_state,
    save_state,
    update_state,
)
from tests.helpers import IS_WINDOWS


class StateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.file = Path(self._tmp.name) / "sub" / "state.json"

    def tearDown(self):
        self._tmp.cleanup()

    def test_sem_arquivo_devolve_estado_vazio(self):
        self.assertEqual(load_state(self.file), empty_state())

    def test_ida_e_volta(self):
        data = empty_state()
        data["shell"]["a"] = {"x": 1}
        save_state(self.file, data)
        self.assertEqual(load_state(self.file)["shell"], {"a": {"x": 1}})

    def test_nao_deixa_temporario_para_tras(self):
        save_state(self.file, empty_state())
        self.assertEqual([p.name for p in self.file.parent.iterdir()], ["state.json"])

    @unittest.skipIf(IS_WINDOWS, "permissão POSIX")
    def test_arquivo_fica_com_modo_0600(self):
        save_state(self.file, empty_state())
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)

    def test_json_corrompido_vira_state_error_que_cita_o_arquivo(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("{nao e json")
        with self.assertRaisesRegex(StateError, "state.json: ilegível"):
            load_state(self.file)

    def test_formato_estranho_e_versao_futura_sao_recusados(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("[]")
        with self.assertRaisesRegex(StateError, "formato desconhecido"):
            load_state(self.file)
        self.file.write_text(json.dumps({"version": STATE_VERSION + 1}))
        with self.assertRaisesRegex(StateError, "mais nova"):
            load_state(self.file)

    def test_arquivo_ilegivel_vira_state_error(self):
        self.file.parent.mkdir(parents=True)
        cases = {
            "nao utf-8": bytes([0x80, 0x81, 0x82]),
            "aninhamento absurdo": b"[" * 200_000,
            "vazio": b"",
        }
        for label, raw in cases.items():
            with self.subTest(label=label):
                self.file.write_bytes(raw)
                with self.assertRaisesRegex(StateError, "state.json: ilegível"):
                    load_state(self.file)

    def test_tipos_errados_nos_campos_sao_recusados(self):
        self.file.parent.mkdir(parents=True)
        variants = [
            {"shell": []},
            {"shell": "x"},
            {"shell": None},
            {"shell": {"~/.bashrc": "texto"}},
            {"backups": {}},
            {"backups": "x"},
            {"backups": None},
            {"automation": []},
            {"automation": {"doctor": 5}},
        ]
        for variant in variants:
            with self.subTest(variant=variant):
                self.file.write_text(json.dumps({"version": 1, **variant}))
                with self.assertRaisesRegex(StateError, "formato inválido"):
                    load_state(self.file)

    def test_estado_antigo_ganha_as_chaves_novas(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps({"version": 1}))
        self.assertEqual(load_state(self.file)["backups"], [])
        self.assertEqual(load_state(self.file)["automation"], {})

    def test_update_state_aplica_a_mudanca(self):
        update_state(self.file, lambda s: s["backups"].append("a"))
        update_state(self.file, lambda s: s["backups"].append("b"))
        self.assertEqual(load_state(self.file)["backups"], ["a", "b"])

    def test_disco_cheio_deixa_o_arquivo_anterior_e_nenhum_temporario(self):
        save_state(self.file, {"version": 1, "x": "antes"})
        before = self.file.read_bytes()
        for step in ("fsync", "replace"):
            full = mock.patch.object(state.os, step, side_effect=OSError(28, "sem espaço"))
            with self.subTest(step=step), full, self.assertRaises(OSError):
                save_state(self.file, {"version": 1, "x": "depois"})
            self.assertEqual(self.file.read_bytes(), before)
            self.assertEqual(list(self.file.parent.iterdir()), [self.file])

    def test_conteudo_vai_ao_disco_antes_da_troca(self):
        """Sem isso, uma queda de energia pode trocar o arquivo bom por um vazio."""
        steps = []
        real_sync, real_replace = os.fsync, os.replace

        def sync(fd):
            steps.append(("fsync", os.fstat(fd).st_size))
            real_sync(fd)

        def swap(src, dst):
            steps.append(("replace", os.stat(src).st_size))
            real_replace(src, dst)

        with (
            mock.patch.object(state.os, "fsync", sync),
            mock.patch.object(state.os, "replace", swap),
        ):
            save_state(self.file, {"version": 1})
        size = self.file.stat().st_size
        self.assertEqual(steps[:2], [("fsync", size), ("replace", size)])
        self.assertEqual(len(steps), 2 if IS_WINDOWS else 3)  # por fim, a pasta

    def test_mudancas_simultaneas_nao_se_perdem(self):
        def add(owner):
            for index in range(15):
                update_state(self.file, lambda s, k=f"{owner}-{index}": s["shell"].update({k: {}}))

        real = state.save_state

        def slow(path, data):
            time.sleep(0.002)  # alarga a janela entre ler e gravar
            real(path, data)

        with mock.patch.object(state, "save_state", slow):
            workers = [threading.Thread(target=add, args=(n,)) for n in range(2)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(30)
        self.assertEqual(len(load_state(self.file)["shell"]), 30)

    def test_estado_preso_por_outro_processo_vira_state_error(self):
        with (
            exclusive(self.file.with_name(state.LOCK_NAME)),
            mock.patch.object(state, "LOCK_WAIT_S", 0.05),
            self.assertRaisesRegex(StateError, "outro ryx"),
        ):
            update_state(self.file, lambda _s: None)

    def test_erro_dentro_da_mudanca_nao_toca_o_arquivo(self):
        save_state(self.file, empty_state())
        before = self.file.read_bytes()

        def boom(_state):
            raise RuntimeError("falhou no meio")

        with self.assertRaises(RuntimeError):
            update_state(self.file, boom)
        self.assertEqual(self.file.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
