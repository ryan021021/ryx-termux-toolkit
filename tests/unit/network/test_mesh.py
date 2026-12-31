"""Mesh v1 (ADR-0004) sem rede: chaves, pareamento, authorized_keys, RPC e cliente falso."""

from __future__ import annotations

import base64
import json
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from ryx.core.paths import mesh_files
from ryx.modules import node
from ryx.network import access, pairing, ssh, wire
from ryx.network.errors import LinkError, MeshBusy, MeshError, StoreError
from ryx.network.identity import Identity, create_identity, load_identity, parse_public_key
from ryx.network.meshstore import locked, save_peers
from tests.helpers import IS_WINDOWS, make_ctx

NOW = 1_800_000_000.0


def blob(key: bytes | None = None, kind: bytes = b"ssh-ed25519") -> bytes:
    key = secrets.token_bytes(32) if key is None else key
    return len(kind).to_bytes(4, "big") + kind + len(key).to_bytes(4, "big") + key


def key_line(raw: bytes | None = None) -> str:
    return "ssh-ed25519 " + base64.b64encode(raw if raw is not None else blob()).decode()


def fake_identity(paths, node_id: str | None = None) -> Identity:
    """Identidade gravada à mão: os testes de unidade não dependem do ssh-keygen."""
    files = mesh_files(paths)
    files.root.mkdir(parents=True, exist_ok=True)
    node_id = node_id or secrets.token_hex(8)
    files.key.write_text("chave privada de teste\n", encoding="utf-8")
    files.pub.write_text(key_line() + f" ryx-node-{node_id}\n", encoding="utf-8")
    files.node.write_text(json.dumps({"node_id": node_id, "version": 1}), encoding="utf-8")
    identity = load_identity(paths)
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
        self.peer_key = parse_public_key(key_line())
        self.command = "/usr/bin/python3 -P -m ryx node rpc"

    def pair(self, peer_id=None, key=None, endpoint=None):
        peer_id = peer_id or self.peer_id
        key = key or self.peer_key
        plan = pairing.plan_pair(self.paths, peer_id, "par", key.line, key.fingerprint, endpoint)
        return pairing.apply_pair(self.paths, self.home, plan, self.command)

    def authorized(self) -> str:
        return access.authorized_keys_path(self.home).read_text(encoding="utf-8")


class ChaveTest(unittest.TestCase):
    def test_aceita_ed25519_e_ignora_comentario(self):
        raw = blob()
        key = parse_public_key(key_line(raw) + " comentário qualquer\n")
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
            with self.subTest(bad=bad[:40]), self.assertRaises(MeshError):
                parse_public_key(bad)

    def test_impressao_digital_no_formato_do_openssh(self):
        key = parse_public_key(key_line(blob(key=bytes(32))))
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
            key = parse_public_key(Path(str(target) + ".pub").read_text(encoding="utf-8"))
        self.assertEqual(done.stdout.split()[1], key.fingerprint)


class SshArgvTest(Base):
    @unittest.skipUnless(shutil.which("ssh"), "ssh ausente")
    def test_o_ssh_de_verdade_le_os_caminhos_com_e_sem_espaco(self):
        end = {"host": "127.0.0.1", "port": 22, "user": "u0_a1"}
        for home in ("semespaco", "Nome Sobrenome"):
            ctx, _lines = make_ctx(self.root / home)
            argv = ssh.ssh_argv(ctx.paths, end, self.peer_id)
            done = subprocess.run(  # noqa: S603
                [argv[0], "-G", *argv[1:]], capture_output=True, text=True, timeout=20
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            read = dict(x.split(" ", 1) for x in done.stdout.splitlines() if " " in x)
            files = mesh_files(ctx.paths)
            self.assertEqual(Path(read["identityfile"]), files.key)
            self.assertEqual(Path(read["userknownhostsfile"]), files.known_hosts)


class PareamentoTest(Base):
    def test_impressao_digital_errada_nao_pareia(self):
        with self.assertRaisesRegex(MeshError, "não confere"):
            pairing.plan_pair(self.paths, self.peer_id, "par", self.peer_key.line, "SHA256:outra")
        self.assertFalse(access.authorized_keys_path(self.home).exists())

    def test_no_nao_pareia_consigo_mesmo(self):
        own = self.me.key
        for peer_id, key in ((self.me.node_id, self.peer_key), (self.peer_id, own)):
            with (
                self.subTest(peer_id=peer_id),
                self.assertRaisesRegex(MeshError, "consigo mesmo"),
            ):
                pairing.plan_pair(self.paths, peer_id, "par", key.line, key.fingerprint)

    def test_id_e_nome_validados(self):
        key = self.peer_key
        for peer_id, name in (("XYZ", "par"), ("0" * 15, "par"), (self.peer_id, "Par Novo")):
            with self.subTest(peer_id=peer_id, name=name), self.assertRaises(MeshError):
                pairing.plan_pair(self.paths, peer_id, name, key.line, key.fingerprint)

    def test_sem_identidade_nao_pareia(self):
        ctx, _ = make_ctx(self.root / "outro")
        key = self.peer_key
        with self.assertRaisesRegex(MeshError, "identidade"):
            pairing.plan_pair(ctx.paths, self.peer_id, "par", key.line, key.fingerprint)

    def test_mesma_chave_em_outro_par_autorizado_e_recusada(self):
        self.pair()
        key = self.peer_key
        with self.assertRaisesRegex(MeshError, "já pertence"):
            pairing.plan_pair(self.paths, secrets.token_hex(8), "outro", key.line, key.fingerprint)

    def test_bloco_preserva_linhas_do_usuario_e_tem_comando_forcado(self):
        target = access.authorized_keys_path(self.home)
        target.parent.mkdir(mode=0o700)
        target.write_text("ssh-ed25519 AAAA minha-chave\n", encoding="utf-8")
        backup = self.pair()
        text = self.authorized()
        self.assertTrue(text.startswith("ssh-ed25519 AAAA minha-chave\n"))
        forced = f"{self.command} --peer {self.peer_id} --key {self.peer_key.fingerprint}"
        self.assertIn(f'restrict,command="{forced} 2>/dev/null" {self.peer_key.line}', text)
        self.assertEqual(text.count(access.START), 1)
        self.assertIsNotNone(backup)
        self.assertEqual(backup.read_text(encoding="utf-8"), "ssh-ed25519 AAAA minha-chave\n")

    @unittest.skipIf(IS_WINDOWS, "modos POSIX")
    def test_duas_identidades_criadas_ao_mesmo_tempo(self):
        """A impressão digital que `init` mostra tem de ser a que ficou no disco."""
        files = mesh_files(self.paths)
        for path in (files.node, files.key, files.pub):
            path.unlink()
        shown = []

        def keygen(_argv, timeout, nested=False):
            if not nested:
                try:
                    other = create_identity(self.paths, lambda a, timeout: keygen(a, timeout, True))
                    shown.append(other)
                except MeshBusy:
                    pass
            files.key.write_text("privada", encoding="utf-8")
            files.pub.write_text(key_line() + "\n", encoding="utf-8")
            return subprocess.CompletedProcess([], 0, "", "")

        shown.append(create_identity(self.paths, keygen))
        kept = load_identity(self.paths)
        self.assertEqual({(i.node_id, i.key.line) for i in shown}, {(kept.node_id, kept.key.line)})

    def test_modos_privados(self):
        self.pair()
        target = access.authorized_keys_path(self.home)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(mesh_files(self.paths).root.stat().st_mode), 0o700)

    @unittest.skipIf(IS_WINDOWS, "links simbólicos")
    def test_authorized_keys_link_simbolico_e_recusado(self):
        real = self.root / "alvo"
        real.write_text("", encoding="utf-8")
        target = access.authorized_keys_path(self.home)
        target.parent.mkdir(mode=0o700)
        target.symlink_to(real)
        with self.assertRaisesRegex(MeshError, "link simbólico"):
            self.pair()
        self.assertEqual(real.read_text(encoding="utf-8"), "")

    def test_marcadores_quebrados_sao_recusados(self):
        target = access.authorized_keys_path(self.home)
        target.parent.mkdir(mode=0o700)
        target.write_text(f"{access.START}\nsem fim\n", encoding="utf-8")
        with self.assertRaisesRegex(MeshError, "marcadores"):
            self.pair()

    def test_revogar_tira_a_linha_e_marca_revogado(self):
        self.pair()
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertNotIn(self.peer_key.line, self.authorized())
        self.assertNotIn(access.START, self.authorized())
        self.assertEqual(pairing.load_peers(self.paths)[self.peer_id]["state"], "REVOKED")
        with self.assertRaisesRegex(MeshError, "já revogado"):
            pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        with self.assertRaisesRegex(MeshError, "desconhecido"):
            pairing.revoke(self.paths, self.home, secrets.token_hex(8), self.command)

    def test_revogacao_cortada_no_meio_termina_na_segunda_vez(self):
        self.pair()
        full = mock.patch.object(access, "_write_authorized_keys", side_effect=OSError(28, "cheio"))
        with full, self.assertRaises(OSError):
            pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertEqual(pairing.load_peers(self.paths)[self.peer_id]["state"], "REVOKED")
        self.assertIn(self.peer_key.line, self.authorized())
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertNotIn(self.peer_key.line, self.authorized())
        with self.assertRaisesRegex(MeshError, "já revogado"):
            pairing.revoke(self.paths, self.home, self.peer_id, self.command)

    def test_mesma_chave_pareada_por_dois_processos_ao_mesmo_tempo(self):
        """Com a chave em dois pares, revogar um deixaria o outro valendo."""
        key = self.peer_key
        plans = [
            pairing.plan_pair(self.paths, peer_id, "par", key.line, key.fingerprint)
            for peer_id in (self.peer_id, "f" * 16)
        ]
        pairing.apply_pair(self.paths, self.home, plans[0], self.command)
        with self.assertRaisesRegex(MeshError, "já pertence"):
            pairing.apply_pair(self.paths, self.home, plans[1], self.command)
        self.assertEqual(self.authorized().count(key.line), 1)

    def test_disco_cheio_nao_estraga_o_authorized_keys(self):
        """Vazio, ele trancaria o dono do lado de fora do próprio ssh."""
        self.pair()
        before = self.authorized()
        full = mock.patch.object(access, "flush_to_disk", side_effect=OSError(28, "sem espaço"))
        with full, self.assertRaises(OSError):
            access.save_text_private(access.authorized_keys_path(self.home), "")
        self.assertEqual(self.authorized(), before)
        names = [f.name for f in access.authorized_keys_path(self.home).parent.iterdir()]
        self.assertEqual(names, ["authorized_keys"])

    def loose(self, name="authorized_keys", prefix=b""):
        path = self.home / ".ssh" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"# nota\n" + prefix + self.peer_key.line.encode() + b" casa\n")
        return path

    def test_chave_ja_solta_no_authorized_keys_nao_pareia(self):
        for name, prefix in (
            ("authorized_keys", b""),
            ("authorized_keys", b'no-pty,environment="A=b c" '),
            ("authorized_keys2", b""),
        ):
            with self.subTest(name=name, prefix=prefix):
                path = self.loose(name, prefix)
                before = path.read_bytes()
                with self.assertRaisesRegex(MeshError, f"{name}, linha 2") as caught:
                    self.pair()
                self.assertNotIn(self.peer_key.line.split()[1], str(caught.exception))
                self.assertEqual(pairing.load_peers(self.paths), {})
                self.assertEqual(path.read_bytes(), before)
                path.unlink()
        # Comentada, ou dentro do bloco do ryx, não conta.
        self.loose(prefix=b"#")
        self.pair()
        self.pair()
        self.assertEqual(access.loose_keys(self.home, self.peer_key), [])

    def test_chave_que_aparece_entre_a_conferencia_e_a_gravacao(self):
        key = self.peer_key
        plan = pairing.plan_pair(self.paths, self.peer_id, "par", key.line, key.fingerprint)
        self.loose()
        with self.assertRaisesRegex(MeshError, "shell livre"):
            pairing.apply_pair(self.paths, self.home, plan, self.command)
        self.assertEqual(pairing.load_peers(self.paths), {})

    def test_bloco_quebrado_nao_esconde_chave_solta(self):
        path = self.loose()
        path.write_bytes(access.START.encode() + b"\n" + path.read_bytes())
        self.assertEqual(access.loose_keys(self.home, self.peer_key), ["authorized_keys, linha 3"])

    def test_authorized_keys_fora_do_utf8_fica_igual_byte_a_byte(self):
        path = self.home / ".ssh" / "authorized_keys"
        path.parent.mkdir()
        mine = b"ssh-rsa AAAA jo\xe3o\r\nssh-rsa BBBB outra\n"
        path.write_bytes(mine)
        self.pair()
        self.assertTrue(path.read_bytes().startswith(mine))
        self.assertIn(self.peer_key.line.encode(), path.read_bytes())
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertEqual(path.read_bytes(), mine)

    def test_pair_que_falha_nao_deixa_o_par_autorizado(self):
        path = self.home / ".ssh" / "authorized_keys"
        path.parent.mkdir()
        path.write_text(f"{access.START}\nsem fim\n", encoding="utf-8")
        with self.assertRaisesRegex(MeshError, "marcadores"):
            self.pair()
        self.assertEqual(pairing.load_peers(self.paths), {})
        path.unlink()
        full = mock.patch.object(access, "_write_authorized_keys", side_effect=OSError(28, "cheio"))
        with full, self.assertRaises(OSError):
            self.pair()
        self.assertEqual(pairing.load_peers(self.paths), {})

    def test_chave_de_par_revogado_exige_confirmacao_propria(self):
        self.pair()
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        key = self.peer_key
        for peer_id in ("f" * 16, self.peer_id):
            with self.subTest(peer_id=peer_id):
                plan = pairing.plan_pair(self.paths, peer_id, "par", key.line, key.fingerprint)
                self.assertEqual(plan.revoked_key, self.peer_id)
                with self.assertRaisesRegex(MeshError, "par revogado"):
                    pairing.apply_pair(self.paths, self.home, plan, self.command)
        self.assertNotIn(key.line, self.authorized())
        pairing.apply_pair(self.paths, self.home, plan, self.command, accept_revoked=True)
        self.assertIn(key.line, self.authorized())
        other = parse_public_key(key_line())
        fresh = pairing.plan_pair(self.paths, "e" * 16, "x", other.line, other.fingerprint)
        self.assertIsNone(fresh.revoked_key)

    def test_chave_revogada_continua_lembrada_se_o_id_volta_com_outra(self):
        self.pair()
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        old, new = self.peer_key, parse_public_key(key_line())
        plan = pairing.plan_pair(self.paths, self.peer_id, "par", new.line, new.fingerprint)
        pairing.apply_pair(self.paths, self.home, plan, self.command)
        back = pairing.plan_pair(self.paths, "f" * 16, "outro", old.line, old.fingerprint)
        self.assertEqual(back.revoked_key, self.peer_id)
        with self.assertRaisesRegex(MeshError, "par revogado"):
            pairing.apply_pair(self.paths, self.home, back, self.command)
        self.assertNotIn(old.line, self.authorized())
        self.assertIn(new.line, self.authorized())

    def test_quebra_de_linha_no_fim_e_recusada(self):
        good = key_line()
        for host, user in (("h\n", "u"), ("h", "u\n")):
            with self.subTest(host=host, user=user), self.assertRaises(MeshError):
                pairing.make_endpoint(host, 22, user, good)
        key = self.peer_key
        for peer_id, name in ((self.peer_id + "\n", "par"), (self.peer_id, "par\n")):
            with self.subTest(peer_id=peer_id, name=name), self.assertRaises(MeshError):
                pairing.plan_pair(self.paths, peer_id, name, key.line, key.fingerprint)
        with self.assertRaises(MeshError):
            access.forced_command({}, python="/usr/bin/python3\n")

    def test_revogar_um_mantem_o_outro(self):
        other_id, other_key = secrets.token_hex(8), parse_public_key(key_line())
        self.pair()
        self.pair(other_id, other_key)
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertNotIn(self.peer_key.line, self.authorized())
        self.assertIn(other_key.line, self.authorized())

    def test_known_hosts_so_com_pares_autorizados(self):
        host_key = parse_public_key(key_line())
        self.pair(endpoint=pairing.make_endpoint("10.0.0.5", 8022, "u0_a1", host_key.line))
        known = mesh_files(self.paths).known_hosts
        self.assertEqual(
            known.read_text(encoding="utf-8"), f"ryx-peer-{self.peer_id} {host_key.line}\n"
        )
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertEqual(known.read_text(encoding="utf-8"), "")

    def test_endereco_validado(self):
        good = key_line()
        for host, port, user in (("-oProxy", 22, "u"), ("h", 0, "u"), ("h", 22, "root;id")):
            with self.subTest(host=host, port=port, user=user), self.assertRaises(MeshError):
                pairing.make_endpoint(host, port, user, good)

    def test_peers_json_corrompido_e_erro_claro(self):
        files = mesh_files(self.paths)
        for text in ("{", json.dumps({"version": 9, "peers": {}}), json.dumps({"version": 1})):
            files.peers.write_text(text, encoding="utf-8")
            with self.subTest(text=text), self.assertRaises(MeshError):
                pairing.load_peers(self.paths)

    def test_registros_com_campo_estragado_dizem_qual_arquivo(self):
        self.pair(endpoint=pairing.make_endpoint("10.0.0.5", 8022, "u0_a1", key_line()))
        path = mesh_files(self.paths).peers
        good = json.loads(path.read_text(encoding="utf-8"))
        endpoint = good["peers"][self.peer_id]["endpoint"]
        for field, value in (
            ("key", "ssh-ed25519 AAAA"),
            ("fingerprint", None),
            ("endpoint", []),
            ("endpoint", {**endpoint, "port": "22"}),
            ("endpoint", {**endpoint, "host": "-oProxyCommand=x"}),
            ("endpoint", {**endpoint, "host_key": None}),
            ("endpoint", {k: v for k, v in endpoint.items() if k != "host_key"}),
        ):
            bad = {**good["peers"][self.peer_id], field: value}
            path.write_text(json.dumps({**good, "peers": {self.peer_id: bad}}), encoding="utf-8")
            with self.subTest(field=field, value=value):
                with self.assertRaisesRegex(StoreError, "peers.json"):
                    pairing.load_peers(self.paths)


class ComandoForcadoTest(unittest.TestCase):
    def test_repassa_ryx_home_e_pythonpath(self):
        env = {"RYX_HOME": "/srv/ryx", "PYTHONPATH": "/src/a:/src/b"}
        command = access.forced_command(env, python="/usr/bin/python3", env_bin="/usr/bin/env")
        self.assertEqual(
            command,
            "/usr/bin/env RYX_HOME=/srv/ryx PYTHONPATH=/src/a:/src/b "
            "/usr/bin/python3 -P -m ryx node rpc",
        )
        self.assertEqual(
            access.forced_command({}, python="/usr/bin/python3"),
            "/usr/bin/python3 -P -m ryx node rpc",
        )

    def test_caminho_relativo_vira_absoluto_na_linha(self):
        # O README manda usar PYTHONPATH=src, e o sshd roda o comando em outra pasta.
        env = {"RYX_HOME": "dados", "PYTHONPATH": "src:/fixo"}
        with mock.patch("os.getcwd", return_value="/srv/ryx"):
            command = access.forced_command(env, python="/usr/bin/python3", env_bin="/usr/bin/env")
        self.assertIn("RYX_HOME=/srv/ryx/dados PYTHONPATH=/srv/ryx/src:/fixo ", command)
        with (
            mock.patch("os.getcwd", return_value="/srv/a b"),
            self.assertRaises(MeshError),
        ):
            access.forced_command(env, python="/usr/bin/python3", env_bin="/usr/bin/env")

    def test_recusa_caracteres_que_escapariam_da_linha(self):
        for env, python in (
            ({}, '/usr/bin/py"thon'),
            ({}, "relativo/python"),
            ({"RYX_HOME": "/srv/a b"}, "/usr/bin/python3"),
            ({"PYTHONPATH": "/a:$HOME"}, "/usr/bin/python3"),
        ):
            with self.subTest(env=env, python=python), self.assertRaises(MeshError):
                access.forced_command(env, python=python, env_bin="/usr/bin/env")


class RpcTest(Base):
    def setUp(self):
        super().setUp()
        self.pair()

    def message(self, **changes) -> bytes:
        body = {"v": 1, "id": secrets.token_hex(16), "ts": int(NOW), "type": "ping"}
        body.update(changes)
        return json.dumps(body).encode()

    def rpc(self, raw: bytes, peer_id=None, now=NOW):
        return wire.handle_rpc(self.paths, peer_id or self.peer_id, raw, "0.1.0", lambda: now)

    def test_ping_e_status(self):
        self.assertEqual(self.rpc(self.message())["result"], {"pong": True})
        status = self.rpc(self.message(type="status"))
        self.assertEqual(status["result"], {"node_id": self.me.node_id, "version": "0.1.0"})

    def test_mensagens_invalidas(self):
        cases = {
            "JSON": b"{",
            "id da mensagem ": self.message(id=secrets.token_hex(16) + "\n"),
            "janela  ": self.message(ts=10**400),
            "janela   ": self.message(ts=-(10**400)),
            "exatamente": self.message(extra=1),
            "versão": self.message(v=2),
            "versão ": self.message(v=True),
            "id da mensagem": self.message(id="curto"),
            "inteiro": self.message(ts=True),
            "inteiro ": self.message(ts="1800000000"),
            "janela": self.message(ts=int(NOW) - wire.CLOCK_SKEW_S - 1),
            "janela ": self.message(ts=int(NOW) + wire.CLOCK_SKEW_S + 1),
            "não permitido": self.message(type="exec"),
            "grande demais": b" " * (wire.MAX_MESSAGE_BYTES + 1),
        }
        for expected, raw in cases.items():
            with self.subTest(expected=expected):
                reply = self.rpc(raw)
                self.assertFalse(reply["ok"])
                self.assertIn(expected.strip(), reply["error"])

    def test_bordas_da_janela_de_tempo_passam(self):
        for ts in (int(NOW) - wire.CLOCK_SKEW_S, int(NOW) + wire.CLOCK_SKEW_S):
            with self.subTest(ts=ts):
                self.assertTrue(self.rpc(self.message(ts=ts))["ok"])

    def test_replay_recusado_e_nonce_e_por_par(self):
        raw = self.message()
        self.assertTrue(self.rpc(raw)["ok"])
        self.assertIn("replay", self.rpc(raw)["error"])
        other_id, other_key = secrets.token_hex(8), parse_public_key(key_line())
        self.pair(other_id, other_key)
        self.assertTrue(self.rpc(raw, peer_id=other_id)["ok"])

    def test_nonces_velhos_saem_do_registro(self):
        self.assertTrue(self.rpc(self.message())["ok"])
        later = NOW + wire.NONCE_TTL_S + 1
        self.assertTrue(self.rpc(self.message(ts=int(later)), now=later)["ok"])
        stored = json.loads(mesh_files(self.paths).nonces.read_text(encoding="utf-8"))
        self.assertEqual(len(stored[self.peer_id]), 1)

    def test_par_desconhecido_ou_revogado_e_recusado(self):
        self.assertEqual(self.rpc(self.message(), peer_id="0" * 16)["error"], "par não autorizado")
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertEqual(self.rpc(self.message())["error"], "par não autorizado")

    def test_chave_da_conexao_tem_de_ser_a_do_registro(self):
        def rpc(key):
            raw = self.message()
            return wire.handle_rpc(self.paths, self.peer_id, raw, "0", lambda: NOW, key=key)

        self.assertTrue(rpc(self.peer_key.fingerprint)["ok"])
        for key in ("", parse_public_key(key_line()).fingerprint):
            with self.subTest(key=key):
                self.assertIn("pareie de novo", rpc(key)["error"])

    def test_erro_inesperado_vira_resposta_generica(self):
        caught = []

        def broken(*_args):
            raise ValueError(f"segredo em {self.root}")

        reply = wire.handle_rpc(
            self.paths, self.peer_id, self.message(type="capabilities"), "0", lambda: NOW,
            {"capabilities": broken}, on_error=caught.append,
        )  # fmt: skip
        self.assertEqual((reply["ok"], reply["error"]), (False, "erro interno neste nó"))
        self.assertIn("segredo", str(caught[0]))

    def test_mesh_ocupado_ou_identidade_estragada_nao_mostra_caminho(self):
        with locked(mesh_files(self.paths)):
            busy = self.rpc(self.message())
        mesh_files(self.paths).node.write_text('{"node_id": 1}', encoding="utf-8")
        for reply in (busy, self.rpc(self.message())):
            self.assertFalse(reply["ok"])
            self.assertNotIn(str(self.root), reply["error"])

    @unittest.skipIf(IS_WINDOWS, "sem flock")
    def test_vagas_por_par(self):
        with ExitStack() as held:
            for _ in range(wire.MAX_RPC_PER_PEER):
                held.enter_context(wire.rpc_slot(self.paths, self.peer_id))
            with self.assertRaises(MeshBusy), wire.rpc_slot(self.paths, self.peer_id):
                pass
            other_id = secrets.token_hex(8)
            self.pair(other_id, parse_public_key(key_line()))
            with wire.rpc_slot(self.paths, other_id):  # a vaga de um não é do outro
                pass
        with wire.rpc_slot(self.paths, self.peer_id):
            pass

    def test_resposta_ecoa_o_id(self):
        raw = self.message()
        self.assertEqual(self.rpc(raw)["id"], json.loads(raw)["id"])

    @unittest.skipIf(IS_WINDOWS, "sem flock")
    def test_trava_de_processo_morto_nao_para_o_mesh_com_nenhum_relogio(self):
        lock = mesh_files(self.paths).lock
        for age in (3600, 0, -86400):  # velha, recente e "do futuro" (o relógio voltou)
            with self.subTest(age=age):
                lock.write_text("", encoding="utf-8")
                os.utime(lock, (time.time() - age,) * 2)
                self.assertTrue(self.rpc(self.message())["ok"])

    @unittest.skipIf(IS_WINDOWS, "sem flock")
    def test_revogar_nao_e_desfeito_por_quem_ficou_suspenso(self):
        # A4: `grant` lê os pares, o Android o suspende por 40 s, e só depois ele grava.
        files = mesh_files(self.paths)
        with locked(files):
            stale = pairing.load_peers(self.paths)
            os.utime(files.lock, (time.time() - 40,) * 2)
            with self.assertRaises(MeshBusy):
                pairing.revoke(self.paths, self.home, self.peer_id, self.command)
            save_peers(self.paths, stale)
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        self.assertEqual(pairing.load_peers(self.paths)[self.peer_id]["state"], "REVOKED")

    @unittest.skipIf(IS_WINDOWS, "sem flock")
    def test_dono_lento_nao_perde_a_trava(self):
        files = mesh_files(self.paths)
        with locked(files):
            os.utime(files.lock, (time.time() - 3600,) * 2)  # o Android congelou o dono
            reply = self.rpc(self.message())
        self.assertEqual((reply["ok"], reply.get("retry")), (False, True))
        self.assertTrue(self.rpc(self.message())["ok"])

    def test_registro_de_nonces_estragado_recusa_sem_derrubar_nem_mostrar_caminho(self):
        nonces = mesh_files(self.paths).nonces
        for text in ("{", "", "[]", json.dumps({self.peer_id: []}), json.dumps({self.peer_id: 1})):
            with self.subTest(text=text):
                nonces.write_text(text, encoding="utf-8")
                reply = self.rpc(self.message())
                self.assertEqual((reply["ok"], reply.get("retry")), (False, True))
                self.assertIn("nonces", reply["error"])
                self.assertNotIn(str(self.root), reply["error"])
                self.assertEqual(nonces.read_text(encoding="utf-8"), text)

    def test_nonce_com_data_estragada_nao_libera_o_replay(self):
        raw = self.message()
        self.assertTrue(self.rpc(raw)["ok"])
        path = mesh_files(self.paths).nonces
        seen = json.loads(path.read_text(encoding="utf-8"))
        seen[self.peer_id] = {nonce: str(ts) for nonce, ts in seen[self.peer_id].items()}
        path.write_text(json.dumps(seen), encoding="utf-8")
        self.assertFalse(self.rpc(raw)["ok"])

    def test_lista_de_pares_estragada_recusa_sem_mostrar_caminho(self):
        mesh_files(self.paths).peers.write_text("{", encoding="utf-8")
        reply = self.rpc(self.message())
        self.assertFalse(reply["ok"])
        self.assertNotIn(str(self.root), reply["error"])


class ClienteTest(Base):
    def setUp(self):
        super().setUp()
        self.host_key = parse_public_key(key_line())
        self.pair(endpoint=pairing.make_endpoint("127.0.0.1", 2222, "user", self.host_key.line))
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
        reply = ssh.call(self.paths, self.peer_id, "ping", self.runner(self.ok), lambda: NOW)
        self.assertTrue(reply["ok"])
        argv, sent, timeout = self.calls[0]
        self.assertEqual(argv[0], "ssh")
        for option in ("StrictHostKeyChecking=yes", "BatchMode=yes", "IdentitiesOnly=yes"):
            self.assertIn(option, argv)
        self.assertEqual(argv[argv.index("-F") + 1], os.devnull)
        self.assertEqual(argv[-3:], ["--", "127.0.0.1", "ryx-rpc"])
        self.assertEqual(json.loads(sent)["ts"], int(NOW))
        self.assertEqual(timeout, ssh.CALL_TIMEOUT_S)

    def test_resposta_de_outra_mensagem_e_recusada(self):
        wrong = self.runner(lambda s: {**self.ok(s), "id": "0" * 32})
        with self.assertRaisesRegex(MeshError, "não corresponde"):
            ssh.call(self.paths, self.peer_id, "ping", wrong)

    def test_sem_resposta_valida_mostra_o_erro_do_ssh(self):
        broken = self.runner("", 255, "Host key verification failed.")
        with self.assertRaisesRegex(MeshError, "Host key verification failed"):
            ssh.call(self.paths, self.peer_id, "ping", broken)

    def test_resposta_que_nao_e_do_protocolo_vira_link_error(self):
        deep = b"[" * 12000 + b"]" * 12000
        cases = {
            "não é UTF-8": b"\xff\xfe",
            "funda": deep,
            "funda dentro": b'{"id": ' + deep + b"}",
            "um pouco funda": b'{"v": 1, "id": "ID", "ok": true, "result": '
            + b"[" * 50
            + b"]" * 50
            + b"}",
            "número gigante": b'{"v": ' + b"9" * 5000 + b"}",
            "lista": b"[]",
            "grande": b" " * (wire.MAX_MESSAGE_BYTES + 1),
        }
        for name, raw in cases.items():

            def answer(argv, input=None, timeout=None, raw=raw):  # noqa: A002
                raw = raw.replace(b"ID", json.loads(input)["id"].encode())
                return subprocess.CompletedProcess(argv, 0, raw, b"\xff")

            with self.subTest(name=name), self.assertRaises(LinkError):
                ssh.call(self.paths, self.peer_id, "ping", answer)

    def exchange(self, code, timeout=20.0):
        return ssh._exchange([sys.executable, "-c", code], timeout=timeout, input="oi")

    def test_troca_com_processo_real_tem_teto_e_prazo(self):
        done = self.exchange("import sys; print(sys.stdin.read()); print('b', file=sys.stderr)")
        self.assertEqual((done.stdout.strip(), done.stderr.strip()), (b"oi", b"b"))
        done = self.exchange("import sys; sys.stdin.close(); sys.exit(3)")
        self.assertEqual((done.returncode, done.stdout), (3, b""))
        endless = "import os\nwhile True: os.write({}, b'x' * 65536)"
        for fd in (1, 2):
            started = time.monotonic()
            with self.subTest(fd=fd), self.assertRaisesRegex(LinkError, "grande demais"):
                self.exchange(endless.format(fd))
            self.assertLess(time.monotonic() - started, 15)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.exchange("import time; time.sleep(60)", timeout=0.5)

    def test_leitura_para_no_teto_sem_guardar_o_resto(self):
        flood = "import os\nfor _ in range(4000): os.write(1, b'x' * 65536)"
        with subprocess.Popen([sys.executable, "-c", flood], stdout=subprocess.PIPE) as process:
            drain = ssh._Drain(process, process.stdout, 1000)
            drain.join(20)
            self.assertTrue(drain.overflow)
            self.assertLessEqual(len(drain.data), 1000 + 8192)

    def test_known_hosts_no_formato_antigo_e_refeito(self):
        known = mesh_files(self.paths).known_hosts
        good = f"ryx-peer-{self.peer_id} {self.host_key.line}\n"
        for old in (f"[127.0.0.1]:2222 {self.host_key.line}\n", None):
            with self.subTest(old=old):
                known.unlink() if old is None else known.write_text(old, encoding="utf-8")
                ssh.call(self.paths, self.peer_id, "ping", self.runner(self.ok), lambda: NOW)
                self.assertEqual(known.read_text(encoding="utf-8"), good)
        self.assertIn(f"HostKeyAlias=ryx-peer-{self.peer_id}", self.calls[0][0])
        # Com o mesh ocupado, a chamada segue; quem manda é o ssh. Não pode parar o sync.
        known.unlink()
        with locked(mesh_files(self.paths)):
            ssh.call(self.paths, self.peer_id, "ping", self.runner(self.ok), lambda: NOW)
        self.assertFalse(known.exists())
        # Linha do par com outra chave não é consertada: quem recusa é o ssh.
        other = f"ryx-peer-{self.peer_id} {key_line()}\n"
        known.write_text(other, encoding="utf-8")
        ssh.call(self.paths, self.peer_id, "ping", self.runner(self.ok), lambda: NOW)
        self.assertEqual(known.read_text(encoding="utf-8"), other)

    def test_ssh_ausente_ou_travado(self):
        missing = self.runner(exc=FileNotFoundError())
        with self.assertRaisesRegex(MeshError, "ssh não encontrado"):
            ssh.call(self.paths, self.peer_id, "ping", missing)
        hung = self.runner(exc=subprocess.TimeoutExpired("ssh", 30))
        with self.assertRaisesRegex(MeshError, "não respondeu"):
            ssh.call(self.paths, self.peer_id, "ping", hung)

    def test_par_sem_endereco_ou_revogado_nao_e_chamado(self):
        other_id, other_key = secrets.token_hex(8), parse_public_key(key_line())
        self.pair(other_id, other_key)
        with self.assertRaisesRegex(MeshError, "sem endereço"):
            ssh.call(self.paths, other_id, "ping", self.runner(self.ok))
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        with self.assertRaisesRegex(MeshError, "não autorizado"):
            ssh.call(self.paths, self.peer_id, "ping", self.runner(self.ok))
        self.assertEqual(self.calls, [])

    def test_tipo_fora_da_lista_nem_sai(self):
        with self.assertRaises(MeshError):
            ssh.call(self.paths, self.peer_id, "exec", self.runner(self.ok))
        self.assertEqual(self.calls, [])


class CliTest(Base):
    def args(self, **values):
        import argparse

        base = {"apply": False, "yes": False, "host": None, "port": 22, "user": None}
        base.update(accept_revoked_key=False, call_only=False)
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
                self.assertFalse(access.authorized_keys_path(self.home).exists())
                self.assertEqual(pairing.load_peers(self.paths), {})
        self.assertTrue(any("[simulação]" in line for line in self.lines))
        node.run(self.args(**common, apply=True, yes=True), self.ctx)
        self.assertIn(key.line, self.authorized())

    def test_revogar_avisa_da_chave_solta_e_nao_apaga(self):
        self.pair()
        path = access.authorized_keys_path(self.home)
        loose = self.peer_key.line + " copiada antes\n"
        path.write_text(loose + path.read_text(encoding="utf-8"), encoding="utf-8")
        node.run(self.args(action="revoke", peer_id=self.peer_id, apply=True), self.ctx)
        self.assertEqual(path.read_text(encoding="utf-8"), loose)
        warning = [line for line in self.lines if "ATENÇÃO" in line]
        self.assertIn("authorized_keys, linha 1", warning[0])
        self.assertNotIn(self.peer_key.line.split()[1], warning[0])

    def test_ambiente_ruim_nao_impede_revogar(self):
        """PYTHONPATH com `:` sobrando não serve para a linha, mas o acesso tem de cair já."""
        other_id, other_key = secrets.token_hex(8), parse_public_key(key_line())
        self.pair()
        self.pair(other_id, other_key)
        args = self.args(action="revoke", peer_id=self.peer_id, apply=True)
        with mock.patch.dict(os.environ, {"PYTHONPATH": "/x:"}):
            with self.assertRaisesRegex(node.UserError, "já é recusado.*PYTHONPATH"):
                node.run(args, self.ctx)
        self.assertEqual(pairing.load_peers(self.paths)[self.peer_id]["state"], "REVOKED")
        with mock.patch.dict(os.environ, {"PYTHONPATH": ""}):
            node.run(args, self.ctx)
        self.assertNotIn(self.peer_key.line, self.authorized())
        self.assertIn(other_key.line, self.authorized())

    def test_ambiente_ruim_nao_atrapalha_quando_nao_sobra_par(self):
        args = self.args(action="revoke", peer_id=self.peer_id, apply=True)
        self.pair()
        with mock.patch.dict(os.environ, {"PYTHONPATH": "/x:"}):
            node.run(args, self.ctx)
        self.assertNotIn(self.peer_key.line, self.authorized())

    def test_parear_chave_revogada_pela_cli(self):
        self.pair()
        pairing.revoke(self.paths, self.home, self.peer_id, self.command)
        key = self.peer_key
        common = {"action": "pair", "peer_id": "f" * 16, "name": "par", "pubkey": key.line}
        common.update(fingerprint=key.fingerprint)
        node.run(self.args(**common), self.ctx)
        self.assertTrue(any("ATENÇÃO" in line and self.peer_id in line for line in self.lines))
        with self.assertRaisesRegex(node.UserError, "accept-revoked-key"):
            node.run(self.args(**common, apply=True, yes=True), self.ctx)
        # A confirmação própria não dispensa as outras duas.
        node.run(self.args(**common, apply=True, accept_revoked_key=True), self.ctx)
        self.assertNotIn("f" * 16, pairing.load_peers(self.paths))
        node.run(self.args(**common, apply=True, yes=True, accept_revoked_key=True), self.ctx)
        self.assertEqual(pairing.load_peers(self.paths)["f" * 16]["state"], "AUTHORIZED")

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
        self.assertFalse(mesh_files(ctx.paths).key.exists())
        self.assertIn("[simulação]", lines[0])
        node.run(self.args(action="init"), self.ctx)
        self.assertIn("já existe", self.lines[-1])

    def test_erro_do_mesh_vira_erro_do_usuario(self):
        with self.assertRaises(node.UserError):
            node.run(self.args(action="revoke", peer_id="0" * 16), self.ctx)


if __name__ == "__main__":
    unittest.main()
