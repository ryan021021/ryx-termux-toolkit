"""Mesh v1 (ADR-0004) sem rede: chaves, pareamento, authorized_keys, RPC e cliente falso."""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ryx import mesh
from ryx.modules import node
from tests.helpers import IS_WINDOWS, make_ctx

NOW = 1_800_000_000.0


def blob(key: bytes | None = None, kind: bytes = b"ssh-ed25519") -> bytes:
    key = secrets.token_bytes(32) if key is None else key
    return len(kind).to_bytes(4, "big") + kind + len(key).to_bytes(4, "big") + key


def key_line(raw: bytes | None = None) -> str:
    return "ssh-ed25519 " + base64.b64encode(raw if raw is not None else blob()).decode()


def fake_identity(paths, node_id: str | None = None) -> mesh.Identity:
    """Identidade gravada à mão: os testes de unidade não dependem do ssh-keygen."""
    files = mesh.mesh_files(paths)
    files.root.mkdir(parents=True, exist_ok=True)
    node_id = node_id or secrets.token_hex(8)
    files.key.write_text("chave privada de teste\n", encoding="utf-8")
    files.pub.write_text(key_line() + f" ryx-node-{node_id}\n", encoding="utf-8")
    files.node.write_text(json.dumps({"node_id": node_id, "version": 1}), encoding="utf-8")
    identity = mesh.load_identity(paths)
    assert identity is not None
    return identity


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ctx, self.lines = make_ctx(self.root)
        self.paths = self.ctx.paths
        self.home = self.paths.home
        self.me = fake_identity(self.paths)
        self.peer_id = secrets.token_hex(8)
        self.peer_key = mesh.parse_public_key(key_line())
        self.command = "/usr/bin/python3 -P -m ryx node rpc"

    def pair(self, peer_id=None, key=None, endpoint=None):
        peer_id = peer_id or self.peer_id
        key = key or self.peer_key
        plan = mesh.plan_pair(self.paths, peer_id, "par", key.line, key.fingerprint, endpoint)
        return mesh.apply_pair(self.paths, self.home, plan, self.command)

    def authorized(self) -> str:
        return mesh.authorized_keys_path(self.home).read_text(encoding="utf-8")


class ChaveTest(unittest.TestCase):
    def test_aceita_ed25519_e_ignora_comentario(self):
        raw = blob()
        key = mesh.parse_public_key(key_line(raw) + " comentário qualquer\n")
        self.assertEqual(key.blob, raw)
        self.assertEqual(key.line, key_line(raw))

    def test_recusa_outro_tipo_base64_ruim_e_quebra_de_linha(self):
        rsa = "ssh-rsa " + base64.b64encode(blob(kind=b"ssh-rsa")).decode()
        for bad in (
            rsa,
            "ssh-ed25519 não-é-base64!!",
            "ssh-ed25519",
            key_line() + "\nssh-ed25519 " + key_line().split()[1],
            key_line(blob(key=b"x" * 31)),
            key_line(blob() + b"sobra"),
            key_line(blob(kind=b"ssh-ed25519")[:20]),
            key_line(blob(kind=b"ssh-dss")),
        ):
            with self.subTest(bad=bad[:40]), self.assertRaises(mesh.MeshError):
                mesh.parse_public_key(bad)

    def test_impressao_digital_no_formato_do_openssh(self):
        key = mesh.parse_public_key(key_line(blob(key=bytes(32))))
        self.assertTrue(key.fingerprint.startswith("SHA256:"))
        self.assertNotIn("=", key.fingerprint)
        self.assertEqual(len(key.fingerprint), len("SHA256:") + 43)

    @unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen ausente")
    def test_impressao_digital_bate_com_ssh_keygen(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "k"
            subprocess.run(  # noqa: S603
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(target)],  # noqa: S607
                check=True,
                capture_output=True,
                timeout=30,
            )
            done = subprocess.run(  # noqa: S603
                ["ssh-keygen", "-l", "-E", "sha256", "-f", str(target) + ".pub"],  # noqa: S607
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
            key = mesh.parse_public_key(Path(str(target) + ".pub").read_text(encoding="utf-8"))
        self.assertEqual(done.stdout.split()[1], key.fingerprint)


class PareamentoTest(Base):
    def test_impressao_digital_errada_nao_pareia(self):
        with self.assertRaisesRegex(mesh.MeshError, "não confere"):
            mesh.plan_pair(self.paths, self.peer_id, "par", self.peer_key.line, "SHA256:outra")
        self.assertFalse(mesh.authorized_keys_path(self.home).exists())

    def test_no_nao_pareia_consigo_mesmo(self):
        own = self.me.key
        for peer_id, key in ((self.me.node_id, self.peer_key), (self.peer_id, own)):
            with (
                self.subTest(peer_id=peer_id),
                self.assertRaisesRegex(mesh.MeshError, "consigo mesmo"),
            ):
                mesh.plan_pair(self.paths, peer_id, "par", key.line, key.fingerprint)

    def test_id_e_nome_validados(self):
        key = self.peer_key
        for peer_id, name in (("XYZ", "par"), ("0" * 15, "par"), (self.peer_id, "Par Novo")):
            with self.subTest(peer_id=peer_id, name=name), self.assertRaises(mesh.MeshError):
                mesh.plan_pair(self.paths, peer_id, name, key.line, key.fingerprint)

    def test_sem_identidade_nao_pareia(self):
        ctx, _ = make_ctx(self.root / "outro")
        key = self.peer_key
        with self.assertRaisesRegex(mesh.MeshError, "identidade"):
            mesh.plan_pair(ctx.paths, self.peer_id, "par", key.line, key.fingerprint)

    def test_mesma_chave_em_outro_par_autorizado_e_recusada(self):
        self.pair()
        key = self.peer_key
        with self.assertRaisesRegex(mesh.MeshError, "já pertence"):
            mesh.plan_pair(self.paths, secrets.token_hex(8), "outro", key.line, key.fingerprint)

    def test_bloco_preserva_linhas_do_usuario_e_tem_comando_forcado(self):
        target = mesh.authorized_keys_path(self.home)
        target.parent.mkdir(mode=0o700)
        target.write_text("ssh-ed25519 AAAA minha-chave\n", encoding="utf-8")
        backup = self.pair()
        text = self.authorized()
        self.assertTrue(text.startswith("ssh-ed25519 AAAA minha-chave\n"))
        line = f'restrict,command="{self.command} --peer {self.peer_id}" {self.peer_key.line}'
        self.assertIn(line, text)
        self.assertEqual(text.count(mesh.START), 1)
        self.assertIsNotNone(backup)
        self.assertEqual(backup.read_text(encoding="utf-8"), "ssh-ed25519 AAAA minha-chave\n")

    @unittest.skipIf(IS_WINDOWS, "modos POSIX")
    def test_modos_privados(self):
        self.pair()
        target = mesh.authorized_keys_path(self.home)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(mesh.mesh_files(self.paths).root.stat().st_mode), 0o700)

    @unittest.skipIf(IS_WINDOWS, "links simbólicos")
    def test_authorized_keys_link_simbolico_e_recusado(self):
        real = self.root / "alvo"
        real.write_text("", encoding="utf-8")
        target = mesh.authorized_keys_path(self.home)
        target.parent.mkdir(mode=0o700)
        target.symlink_to(real)
        with self.assertRaisesRegex(mesh.MeshError, "link simbólico"):
            self.pair()
        self.assertEqual(real.read_text(encoding="utf-8"), "")

    def test_marcadores_quebrados_sao_recusados(self):
        target = mesh.authorized_keys_path(self.home)
        target.parent.mkdir(mode=0o700)
        target.write_text(f"{mesh.START}\nsem fim\n", encoding="utf-8")
        with self.assertRaisesRegex(mesh.MeshError, "marcadores"):
            self.pair()

    def test_revogar_tira_a_linha_e_marca_revogado(self):
        self.pair()
        mesh.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertNotIn(self.peer_key.line, self.authorized())
        self.assertNotIn(mesh.START, self.authorized())
        self.assertEqual(mesh.load_peers(self.paths)[self.peer_id]["state"], "REVOKED")
        with self.assertRaisesRegex(mesh.MeshError, "já revogado"):
            mesh.revoke(self.paths, self.home, self.peer_id, self.command)
        with self.assertRaisesRegex(mesh.MeshError, "desconhecido"):
            mesh.revoke(self.paths, self.home, secrets.token_hex(8), self.command)

    def test_revogacao_cortada_no_meio_termina_na_segunda_vez(self):
        self.pair()
        full = mock.patch.object(mesh, "_write_authorized_keys", side_effect=OSError(28, "cheio"))
        with full, self.assertRaises(OSError):
            mesh.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertEqual(mesh.load_peers(self.paths)[self.peer_id]["state"], "REVOKED")
        self.assertIn(self.peer_key.line, self.authorized())
        mesh.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertNotIn(self.peer_key.line, self.authorized())
        with self.assertRaisesRegex(mesh.MeshError, "já revogado"):
            mesh.revoke(self.paths, self.home, self.peer_id, self.command)

    def test_disco_cheio_nao_estraga_o_authorized_keys(self):
        """Vazio, ele trancaria o dono do lado de fora do próprio ssh."""
        self.pair()
        before = self.authorized()
        full = mock.patch.object(mesh, "flush_to_disk", side_effect=OSError(28, "sem espaço"))
        with full, self.assertRaises(OSError):
            mesh.save_text_private(mesh.authorized_keys_path(self.home), "")
        self.assertEqual(self.authorized(), before)
        names = [f.name for f in mesh.authorized_keys_path(self.home).parent.iterdir()]
        self.assertEqual(names, ["authorized_keys"])

    def test_revogar_um_mantem_o_outro(self):
        other_id, other_key = secrets.token_hex(8), mesh.parse_public_key(key_line())
        self.pair()
        self.pair(other_id, other_key)
        mesh.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertNotIn(self.peer_key.line, self.authorized())
        self.assertIn(other_key.line, self.authorized())

    def test_known_hosts_so_com_pares_autorizados(self):
        host_key = mesh.parse_public_key(key_line())
        self.pair(endpoint=mesh.make_endpoint("10.0.0.5", 8022, "u0_a1", host_key.line))
        known = mesh.mesh_files(self.paths).known_hosts
        self.assertEqual(known.read_text(encoding="utf-8"), f"[10.0.0.5]:8022 {host_key.line}\n")
        mesh.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertEqual(known.read_text(encoding="utf-8"), "")

    def test_endereco_validado(self):
        good = key_line()
        for host, port, user in (("-oProxy", 22, "u"), ("h", 0, "u"), ("h", 22, "root;id")):
            with self.subTest(host=host, port=port, user=user), self.assertRaises(mesh.MeshError):
                mesh.make_endpoint(host, port, user, good)

    def test_peers_json_corrompido_e_erro_claro(self):
        files = mesh.mesh_files(self.paths)
        for text in ("{", json.dumps({"version": 9, "peers": {}}), json.dumps({"version": 1})):
            files.peers.write_text(text, encoding="utf-8")
            with self.subTest(text=text), self.assertRaises(mesh.MeshError):
                mesh.load_peers(self.paths)


class ComandoForcadoTest(unittest.TestCase):
    def test_repassa_ryx_home_e_pythonpath(self):
        env = {"RYX_HOME": "/srv/ryx", "PYTHONPATH": "/src/a:/src/b"}
        command = mesh.forced_command(env, python="/usr/bin/python3", env_bin="/usr/bin/env")
        self.assertEqual(
            command,
            "/usr/bin/env RYX_HOME=/srv/ryx PYTHONPATH=/src/a:/src/b "
            "/usr/bin/python3 -P -m ryx node rpc",
        )
        self.assertEqual(
            mesh.forced_command({}, python="/usr/bin/python3"),
            "/usr/bin/python3 -P -m ryx node rpc",
        )

    def test_recusa_caracteres_que_escapariam_da_linha(self):
        for env, python in (
            ({}, '/usr/bin/py"thon'),
            ({}, "relativo/python"),
            ({"RYX_HOME": "/srv/a b"}, "/usr/bin/python3"),
            ({"PYTHONPATH": "/a:$HOME"}, "/usr/bin/python3"),
        ):
            with self.subTest(env=env, python=python), self.assertRaises(mesh.MeshError):
                mesh.forced_command(env, python=python, env_bin="/usr/bin/env")


class RpcTest(Base):
    def setUp(self):
        super().setUp()
        self.pair()

    def message(self, **changes) -> bytes:
        body = {"v": 1, "id": secrets.token_hex(16), "ts": int(NOW), "type": "ping"}
        body.update(changes)
        return json.dumps(body).encode()

    def rpc(self, raw: bytes, peer_id=None, now=NOW):
        return mesh.handle_rpc(self.paths, peer_id or self.peer_id, raw, "0.1.0", lambda: now)

    def test_ping_e_status(self):
        self.assertEqual(self.rpc(self.message())["result"], {"pong": True})
        status = self.rpc(self.message(type="status"))
        self.assertEqual(status["result"], {"node_id": self.me.node_id, "version": "0.1.0"})

    def test_mensagens_invalidas(self):
        cases = {
            "JSON": b"{",
            "exatamente": self.message(extra=1),
            "versão": self.message(v=2),
            "versão ": self.message(v=True),
            "id da mensagem": self.message(id="curto"),
            "inteiro": self.message(ts=True),
            "inteiro ": self.message(ts="1800000000"),
            "janela": self.message(ts=int(NOW) - mesh.CLOCK_SKEW_S - 1),
            "janela ": self.message(ts=int(NOW) + mesh.CLOCK_SKEW_S + 1),
            "não permitido": self.message(type="exec"),
            "grande demais": b" " * (mesh.MAX_MESSAGE_BYTES + 1),
        }
        for expected, raw in cases.items():
            with self.subTest(expected=expected):
                reply = self.rpc(raw)
                self.assertFalse(reply["ok"])
                self.assertIn(expected.strip(), reply["error"])

    def test_bordas_da_janela_de_tempo_passam(self):
        for ts in (int(NOW) - mesh.CLOCK_SKEW_S, int(NOW) + mesh.CLOCK_SKEW_S):
            with self.subTest(ts=ts):
                self.assertTrue(self.rpc(self.message(ts=ts))["ok"])

    def test_replay_recusado_e_nonce_e_por_par(self):
        raw = self.message()
        self.assertTrue(self.rpc(raw)["ok"])
        self.assertIn("replay", self.rpc(raw)["error"])
        other_id, other_key = secrets.token_hex(8), mesh.parse_public_key(key_line())
        self.pair(other_id, other_key)
        self.assertTrue(self.rpc(raw, peer_id=other_id)["ok"])

    def test_nonces_velhos_saem_do_registro(self):
        self.assertTrue(self.rpc(self.message())["ok"])
        later = NOW + mesh.NONCE_TTL_S + 1
        self.assertTrue(self.rpc(self.message(ts=int(later)), now=later)["ok"])
        stored = json.loads(mesh.mesh_files(self.paths).nonces.read_text(encoding="utf-8"))
        self.assertEqual(len(stored[self.peer_id]), 1)

    def test_par_desconhecido_ou_revogado_e_recusado(self):
        self.assertEqual(self.rpc(self.message(), peer_id="0" * 16)["error"], "par não autorizado")
        mesh.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertEqual(self.rpc(self.message())["error"], "par não autorizado")

    def test_resposta_ecoa_o_id(self):
        raw = self.message()
        self.assertEqual(self.rpc(raw)["id"], json.loads(raw)["id"])

    @unittest.skipIf(IS_WINDOWS, "sem flock")
    def test_trava_de_processo_morto_nao_para_o_mesh_com_nenhum_relogio(self):
        lock = mesh.mesh_files(self.paths).lock
        for age in (3600, 0, -86400):  # velha, recente e "do futuro" (o relógio voltou)
            with self.subTest(age=age):
                lock.write_text("", encoding="utf-8")
                os.utime(lock, (time.time() - age,) * 2)
                self.assertTrue(self.rpc(self.message())["ok"])

    @unittest.skipIf(IS_WINDOWS, "sem flock")
    def test_dono_lento_nao_perde_a_trava(self):
        files = mesh.mesh_files(self.paths)
        with mesh.locked(files):
            os.utime(files.lock, (time.time() - 3600,) * 2)  # o Android congelou o dono
            reply = self.rpc(self.message())
        self.assertEqual((reply["ok"], reply.get("retry")), (False, True))
        self.assertTrue(self.rpc(self.message())["ok"])

    def test_registro_de_nonces_estragado_recusa_sem_derrubar_nem_mostrar_caminho(self):
        nonces = mesh.mesh_files(self.paths).nonces
        for text in ("{", "", "[]", json.dumps({self.peer_id: []}), json.dumps({self.peer_id: 1})):
            with self.subTest(text=text):
                nonces.write_text(text, encoding="utf-8")
                reply = self.rpc(self.message())
                self.assertEqual((reply["ok"], reply.get("retry")), (False, True))
                self.assertIn("nonces", reply["error"])
                self.assertNotIn(str(self.root), reply["error"])
                self.assertEqual(nonces.read_text(encoding="utf-8"), text)

    def test_lista_de_pares_estragada_recusa_sem_mostrar_caminho(self):
        mesh.mesh_files(self.paths).peers.write_text("{", encoding="utf-8")
        reply = self.rpc(self.message())
        self.assertFalse(reply["ok"])
        self.assertNotIn(str(self.root), reply["error"])


class ClienteTest(Base):
    def setUp(self):
        super().setUp()
        self.host_key = mesh.parse_public_key(key_line())
        self.pair(endpoint=mesh.make_endpoint("127.0.0.1", 2222, "user", self.host_key.line))
        self.calls = []

    def runner(self, reply=None, returncode=0, stderr="", exc=None):
        def run(argv, input=None, timeout=None):  # noqa: A002
            self.calls.append((argv, input, timeout))
            if exc is not None:
                raise exc
            sent = json.loads(input)
            body = reply(sent) if callable(reply) else reply
            out = json.dumps(body) if isinstance(body, dict) else (body or "")
            return subprocess.CompletedProcess(argv, returncode, out, stderr)

        return run

    def ok(self, sent):
        return {"v": 1, "id": sent["id"], "ok": True, "result": {"pong": True}}

    def test_chamada_ok_e_argv_fechado(self):
        reply = mesh.call(self.paths, self.peer_id, "ping", self.runner(self.ok), lambda: NOW)
        self.assertTrue(reply["ok"])
        argv, sent, timeout = self.calls[0]
        self.assertEqual(argv[0], "ssh")
        for option in ("StrictHostKeyChecking=yes", "BatchMode=yes", "IdentitiesOnly=yes"):
            self.assertIn(option, argv)
        self.assertEqual(argv[argv.index("-F") + 1], os.devnull)
        self.assertEqual(argv[-3:], ["--", "127.0.0.1", "ryx-rpc"])
        self.assertEqual(json.loads(sent)["ts"], int(NOW))
        self.assertEqual(timeout, mesh.CALL_TIMEOUT_S)

    def test_resposta_de_outra_mensagem_e_recusada(self):
        wrong = self.runner(lambda s: {**self.ok(s), "id": "0" * 32})
        with self.assertRaisesRegex(mesh.MeshError, "não corresponde"):
            mesh.call(self.paths, self.peer_id, "ping", wrong)

    def test_sem_resposta_valida_mostra_o_erro_do_ssh(self):
        broken = self.runner("", 255, "Host key verification failed.")
        with self.assertRaisesRegex(mesh.MeshError, "Host key verification failed"):
            mesh.call(self.paths, self.peer_id, "ping", broken)

    def test_ssh_ausente_ou_travado(self):
        missing = self.runner(exc=FileNotFoundError())
        with self.assertRaisesRegex(mesh.MeshError, "ssh não encontrado"):
            mesh.call(self.paths, self.peer_id, "ping", missing)
        hung = self.runner(exc=subprocess.TimeoutExpired("ssh", 30))
        with self.assertRaisesRegex(mesh.MeshError, "não respondeu"):
            mesh.call(self.paths, self.peer_id, "ping", hung)

    def test_par_sem_endereco_ou_revogado_nao_e_chamado(self):
        other_id, other_key = secrets.token_hex(8), mesh.parse_public_key(key_line())
        self.pair(other_id, other_key)
        with self.assertRaisesRegex(mesh.MeshError, "sem endereço"):
            mesh.call(self.paths, other_id, "ping", self.runner(self.ok))
        mesh.revoke(self.paths, self.home, self.peer_id, self.command)
        with self.assertRaisesRegex(mesh.MeshError, "não autorizado"):
            mesh.call(self.paths, self.peer_id, "ping", self.runner(self.ok))
        self.assertEqual(self.calls, [])

    def test_tipo_fora_da_lista_nem_sai(self):
        with self.assertRaises(mesh.MeshError):
            mesh.call(self.paths, self.peer_id, "exec", self.runner(self.ok))
        self.assertEqual(self.calls, [])


class CliTest(Base):
    def args(self, **values):
        import argparse

        base = {"apply": False, "yes": False, "host": None, "port": 22, "user": None}
        base.update(host_key=None, host_key_file=None, pubkey=None, pubkey_file=None)
        base.update(values)
        return argparse.Namespace(**base)

    def test_pair_sem_apply_ou_sem_yes_nao_grava(self):
        key = self.peer_key
        common = {"action": "pair", "peer_id": self.peer_id, "name": "par"}
        common.update(pubkey=key.line, fingerprint=key.fingerprint)
        for flags in ({}, {"apply": True}):
            with self.subTest(flags=flags):
                self.assertEqual(node.run(self.args(**common, **flags), self.ctx), 0)
                self.assertFalse(mesh.authorized_keys_path(self.home).exists())
                self.assertEqual(mesh.load_peers(self.paths), {})
        self.assertTrue(any("[simulação]" in line for line in self.lines))
        node.run(self.args(**common, apply=True, yes=True), self.ctx)
        self.assertIn(key.line, self.authorized())

    def test_endereco_incompleto_e_recusado(self):
        key = self.peer_key
        args = self.args(
            action="pair",
            peer_id=self.peer_id,
            name="par",
            pubkey=key.line,
            fingerprint=key.fingerprint,
            host="10.0.0.2",
        )
        with self.assertRaisesRegex(node.UserError, "juntos"):
            node.run(args, self.ctx)

    def test_init_simulado_e_identidade_existente(self):
        ctx, lines = make_ctx(self.root / "novo")
        node.run(self.args(action="init"), ctx)
        self.assertFalse(mesh.mesh_files(ctx.paths).key.exists())
        self.assertIn("[simulação]", lines[0])
        node.run(self.args(action="init"), self.ctx)
        self.assertIn("já existe", self.lines[-1])

    def test_erro_do_mesh_vira_erro_do_usuario(self):
        with self.assertRaises(node.UserError):
            node.run(self.args(action="revoke", peer_id="0" * 16), self.ctx)


if __name__ == "__main__":
    unittest.main()
