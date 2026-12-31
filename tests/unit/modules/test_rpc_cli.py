"""`ryx node rpc` em processo separado: o que sai para o par e o que fica neste nó."""

from __future__ import annotations

import json
import os
import secrets
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

from ryx.core.paths import mesh_files
from ryx.network import mesh_tasks, rpclog, wire
from ryx.network.errors import MeshError
from tests.helpers import IS_WINDOWS, REPO
from tests.unit.network.test_mesh import Base


class RpcCliTest(Base):
    def setUp(self):
        super().setUp()
        self.pair()
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith(("RYX_", "XDG_"))},
            "HOME": str(self.home),
            "RYX_HOME": str(self.paths.state_dir.parent),
            "PYTHONPATH": str(REPO / "src"),
            "PYTHONIOENCODING": "utf-8",
        }
        self.log = self.paths.state_dir / rpclog.LOG_NAME

    def start(self, *extra):
        argv = [sys.executable, "-m", "ryx", "node", "rpc", "--peer", self.peer_id, *extra]
        proc = subprocess.Popen(
            argv, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )  # fmt: skip
        self.addCleanup(proc.communicate)
        self.addCleanup(proc.kill)
        return proc

    def rpc(self, message, key=None):
        proc = self.start("--key", key or self.peer_key.fingerprint)
        out, err = proc.communicate(json.dumps(message), timeout=30)
        return json.loads(out), err

    def test_recusa_vai_para_o_log_e_nao_para_o_stderr(self):
        reply, err = self.rpc(wire.new_message("ping"))
        self.assertEqual((reply["ok"], err, self.log.exists()), (True, "", False))
        mesh_files(self.paths).nonces.write_text("{", encoding="utf-8")
        reply, err = self.rpc(wire.new_message("ping"))
        self.assertEqual((reply["ok"], err), (False, ""))
        self.assertNotIn(str(self.root), json.dumps(reply))
        self.assertIn(str(mesh_files(self.paths).nonces), self.log.read_text("utf-8"))
        if not IS_WINDOWS:
            self.assertEqual(stat.S_IMODE(self.log.stat().st_mode), 0o600)

    def test_resposta_sai_em_utf8_valido_com_qualquer_ambiente_e_texto(self):
        """O sshd não repassa o idioma; quem chama só lê UTF-8."""
        self.env["PYTHONIOENCODING"] = "latin-1"
        old = {**wire.new_message("ping"), "ts": 0}
        self.assertIn("fora da janela", self.rpc(old)[0]["error"])
        mesh_tasks.grant(self.paths, self.peer_id, "validate-config")
        body = {"key": "a" * 32, "kind": "validate-config", "args": {"text": '"\ud800ção" = 1'}}
        reply, err = self.rpc(wire.new_message("submit", body=body))
        self.assertEqual((reply["result"]["state"], err), ("SUCCEEDED", ""), reply)

    def test_sem_a_chave_na_linha_manda_parear_de_novo(self):
        out, _ = self.start().communicate(json.dumps(wire.new_message("ping")), timeout=30)
        self.assertIn("pareie de novo", json.loads(out)["error"])

    @unittest.skipIf(IS_WINDOWS, "select em pipe")
    def test_mensagem_que_nunca_termina_tem_prazo(self):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, write_fd)
        os.write(write_fd, b'{"v": 1')
        with os.fdopen(read_fd, "rb") as stream:
            started = time.monotonic()
            with self.assertRaisesRegex(MeshError, "não chegou inteira"):
                wire.read_message(stream, timeout=0.3)
            self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(wire.read_message.__defaults__, (10,))

    def test_log_tem_teto_e_nao_aceita_segredo_nem_linha_forjada(self):
        secret = secrets.token_hex(20)
        with mock.patch.object(rpclog, "MAX_LOG_BYTES", 2000):
            for _ in range(50):
                rpclog.note(self.paths, f"par\nforjado token={secret} " + "x" * 5000)
        text = self.log.read_text(encoding="utf-8")
        self.assertLessEqual(self.log.stat().st_size, 2000)
        self.assertNotIn(secret, text)
        self.assertNotIn("\nforjado", text)
        names = sorted(f.name for f in self.log.parent.glob("rpc.log*"))
        self.assertEqual(names, ["rpc.log", "rpc.log.1"])

    def test_texto_enorme_do_par_e_cortado_antes_da_mascara(self):
        """A máscara custa segundos em 60 KB escolhidos a dedo, e o par manda quantos quiser."""
        with mock.patch.object(rpclog, "redact", side_effect=lambda text: text) as mask:
            rpclog.note(self.paths, "token" * 12000)
        self.assertLessEqual(len(mask.call_args.args[0]), rpclog.MAX_RAW)
        message = {**wire.new_message("ping"), "v": "token" * 12000}
        with self.assertRaises(MeshError) as caught:
            wire._validate_message(json.dumps(message).encode(), time.time())
        self.assertLess(len(str(caught.exception)), 1000)


if __name__ == "__main__":
    unittest.main()
