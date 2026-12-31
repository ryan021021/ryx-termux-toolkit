"""Backup forjado: o manifesto e o .sha256 podem estar 'certos' e o arquivo ainda ser hostil."""

import hashlib
import io
import json
import os
import tarfile
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

from ryx.host import backup
from ryx.host.backup import BackupError, restore_backup, verify_backup


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def forge(
    directory: Path,
    entries,
    members,
    name="ryx-20260101-000000.tar.gz",
    manifest=None,
    raw_manifest=None,
) -> Path:
    """Monta um .tar.gz com sidecar válido. `members` mapeia nome (ou TarInfo) -> bytes."""
    archive = directory / name
    payload = manifest if manifest is not None else {"version": 1, "files": entries}
    raw = raw_manifest if raw_manifest is not None else json.dumps(payload).encode()
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("manifest.json")
        info.size = len(raw)
        tar.addfile(info, io.BytesIO(raw))
        for member, data in members.items():
            if isinstance(member, tarfile.TarInfo):
                tar.addfile(member)
                continue
            info = tarfile.TarInfo(member)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_name(archive.name + ".sha256").write_text(f"{digest}  {archive.name}\n")
    return archive


def entry(rel, data=b"conteudo", member="files/0", **extra):
    base = {"member": member, "rel": rel, "sha256": sha(data), "size": len(data), "mode": 0o600}
    return {**base, **extra}


class HostileBackupTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.dest = self.root / "dest"

    def tearDown(self):
        self._tmp.cleanup()

    def assert_nothing_outside_dest(self):
        self.assertEqual(list(self.root.rglob("evil*")), [])

    def test_caminhos_que_escapam_do_destino_sao_recusados(self):
        for rel in (
            "../evil",
            "a/../../evil",
            "/abs/evil",
            "C:/evil",
            "a\\..\\evil",
            "x\x00/evil",
            "..",
        ):
            with self.subTest(rel=rel):
                archive = forge(self.root, [entry(rel)], {"files/0": b"conteudo"})
                with self.assertRaises(BackupError):
                    restore_backup(archive, self.dest)
                self.assert_nothing_outside_dest()
                archive.unlink()

    def test_conteudo_diferente_do_manifesto_e_detectado(self):
        archive = forge(self.root, [entry("home/a")], {"files/0": b"trocado!"})
        self.assertTrue(any("difere" in p for p in verify_backup(archive)))
        with self.assertRaises(BackupError):
            restore_backup(archive, self.dest)
        self.assertFalse((self.dest / "home" / "a").exists())

    def test_nome_de_membro_fora_do_padrao_e_recusado(self):
        for member in ("../evil", "files/../../evil", "/etc/passwd", "manifest.json", "files/x"):
            with self.subTest(member=member):
                archive = forge(
                    self.root, [entry("home/a", member=member)], {"files/0": b"conteudo"}
                )
                problems = verify_backup(archive)
                self.assertTrue(any("ausente ou nome inválido" in p for p in problems), problems)
                with self.assertRaises(BackupError):
                    restore_backup(archive, self.dest)
                archive.unlink()

    def test_membro_que_e_link_simbolico_nao_e_seguido(self):
        link = tarfile.TarInfo("files/0")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        archive = forge(self.root, [entry("home/a")], {link: b""})
        problems = verify_backup(archive)
        self.assertTrue(any("files/0: ausente ou nome inválido" in p for p in problems), problems)
        with self.assertRaises(BackupError):
            restore_backup(archive, self.dest)
        self.assertFalse((self.dest / "home" / "a").exists())

    def test_manifesto_malformado_nao_vira_traceback(self):
        cases = {
            "entradas que nao sao objetos": (
                {"version": 1, "files": ["x", 3, None]},
                "lista de arquivos válida",
            ),
            "files nao e lista": ({"version": 1, "files": {"a": 1}}, "lista de arquivos válida"),
            "versao desconhecida": (
                {"version": 99, "files": []},
                "versão de manifesto desconhecida",
            ),
            "raiz nao e objeto": ([1, 2], "versão de manifesto desconhecida"),
        }
        for label, (manifest, expected) in cases.items():
            with self.subTest(label=label):
                archive = forge(self.root, [], {}, manifest=manifest)
                problems = verify_backup(archive)
                self.assertTrue(any(expected in p for p in problems), problems)
                with self.assertRaises(BackupError):
                    restore_backup(archive, self.dest)
                archive.unlink()

    def test_modo_invalido_no_manifesto_vira_erro_de_backup(self):
        archive = forge(self.root, [entry("home/a", mode="abc")], {"files/0": b"conteudo"})
        with self.assertRaises(BackupError):
            restore_backup(archive, self.dest)
        self.assertFalse((self.dest / "home" / "a").exists())
        archive = forge(self.root, [entry("home/a", mode=float("inf"))], {"files/0": b"conteudo"})
        with self.assertRaisesRegex(BackupError, "modo inválido"):
            restore_backup(archive, self.dest)

    def test_texto_do_manifesto_nao_mexe_no_terminal(self):
        evil = "\x1b]0;PWN\x07\n\x1b[2J"
        archive = forge(self.root, [entry("home/a", member=evil)], {"files/0": b"conteudo"})
        for problem in verify_backup(archive):
            self.assertTrue(problem.isprintable(), problem)
        twice = [entry(f"home/{evil}"), entry(f"home/{evil}")]
        with self.assertRaisesRegex(BackupError, "destino repetido") as caught:
            restore_backup(forge(self.root, twice, {"files/0": b"conteudo"}), self.dest)
        self.assertTrue(str(caught.exception).isprintable())

    def test_modo_nao_vira_setuid(self):
        archive = forge(self.root, [entry("home/a", mode=0o4777)], {"files/0": b"conteudo"})
        restore_backup(archive, self.dest)
        self.assertEqual((self.dest / "home" / "a").stat().st_mode & 0o7000, 0)

    def test_gzip_truncado_nao_levanta_excecao_solta(self):
        junk = self.root / "ryx-20260101-000001.tar.gz"
        junk.write_bytes(b"\x1f\x8b\x08\x00lixo")
        junk.with_name(junk.name + ".sha256").write_text(f"{sha(junk.read_bytes())}  x\n")
        problems = verify_backup(junk)
        self.assertTrue(any("arquivo ilegível" in p for p in problems), problems)
        with self.assertRaises(BackupError):
            restore_backup(junk, self.dest)

    def test_sidecar_de_outro_arquivo_e_recusado(self):
        archive = forge(self.root, [entry("home/a")], {"files/0": b"conteudo"})
        archive.with_name(archive.name + ".sha256").write_text(f"{'0' * 64}  x\n")
        self.assertTrue(any("SHA-256" in p for p in verify_backup(archive)))
        with self.assertRaises(BackupError):
            restore_backup(archive, self.dest)

    def test_manifesto_ilegivel_vira_problema_e_nao_excecao(self):
        cases = {
            "bytes que nao sao utf-8": b"{\x80\x81",
            "aninhamento absurdo": b"[" * 200_000,
            "json vazio": b"",
        }
        for label, raw in cases.items():
            with self.subTest(label=label):
                archive = forge(self.root, [], {}, raw_manifest=raw)
                problems = verify_backup(archive)
                self.assertTrue(
                    any("manifesto ausente ou ilegível" in p for p in problems), problems
                )
                with self.assertRaises(BackupError):
                    restore_backup(archive, self.dest)
                archive.unlink()

    def test_sidecar_ilegivel_ou_vazio_vira_problema(self):
        archive = forge(self.root, [entry("home/a")], {"files/0": b"conteudo"})
        sidecar = archive.with_name(archive.name + ".sha256")
        for label, raw in (("nao utf-8", b"\xff\xfe\x80"), ("vazio", b"")):
            with self.subTest(label=label):
                sidecar.write_bytes(raw)
                problems = verify_backup(archive)
                self.assertTrue(any(".sha256" in p for p in problems), problems)
                with self.assertRaises(BackupError):
                    restore_backup(archive, self.dest)

    def test_targz_que_sumiu_nao_levanta_filenotfound(self):
        problems = verify_backup(self.root / "ryx-20260101-000000.tar.gz")
        self.assertTrue(any("não existe" in p for p in problems), problems)

    def test_destinos_repetidos_ou_aninhados_sao_recusados_antes_de_gravar(self):
        cases = {
            "mesmo rel duas vezes": ["home/a", "home/a"],
            "rel e prefixo dele": ["home/a", "home/a/b"],
            "prefixo vem depois": ["home/a/b", "home/a"],
            "mesmo rel com ponto": ["home/a", "home/./a"],
        }
        for label, rels in cases.items():
            with self.subTest(label=label):
                entries = [entry(rel, member=f"files/{i}") for i, rel in enumerate(rels)]
                members = {f"files/{i}": b"conteudo" for i in range(len(rels))}
                archive = forge(self.root, entries, members)
                with self.assertRaisesRegex(BackupError, "repetido|aninhado"):
                    restore_backup(archive, self.dest)
                self.assertFalse(self.dest.exists() and any(self.dest.rglob("*")))
                archive.unlink()

    def test_rel_ponto_e_dois_pontos_viram_backup_error(self):
        for rel in (".", "./", "home/C:/x", "a:b"):
            with self.subTest(rel=rel):
                archive = forge(self.root, [entry(rel)], {"files/0": b"conteudo"})
                with self.assertRaisesRegex(BackupError, "caminho recusado"):
                    restore_backup(archive, self.dest)
                archive.unlink()

    def test_caminho_com_link_no_destino_que_escapa_e_recusado(self):
        outside = self.root / "outside"
        outside.mkdir()
        self.dest.mkdir()
        link_dir = self.dest / "link_sub"
        symlink_created = False
        try:
            link_dir.symlink_to(outside)
            symlink_created = True
        except (OSError, NotImplementedError):
            pass

        archive = forge(self.root, [entry("link_sub/evil.txt")], {"files/0": b"conteudo"})
        if symlink_created:
            with self.assertRaisesRegex(BackupError, "sairia do destino"):
                restore_backup(archive, self.dest)
            self.assertFalse((outside / "evil.txt").exists())
        else:
            orig_resolve = Path.resolve

            def fake_resolve(p, *args, **kwargs):
                if p == link_dir / "evil.txt" or p.parent == link_dir:
                    return outside / "evil.txt"
                return orig_resolve(p, *args, **kwargs)

            with mock.patch.object(Path, "resolve", fake_resolve):
                with self.assertRaisesRegex(BackupError, "sairia do destino"):
                    restore_backup(archive, self.dest)

    def test_membro_com_nome_valido_mas_ausente_no_tar_e_recusado(self):
        archive = forge(self.root, [entry("home/a", member="files/99")], {"files/0": b"conteudo"})
        problems = verify_backup(archive)
        self.assertTrue(any("files/99: ausente ou nome inválido" in p for p in problems), problems)
        with self.assertRaises(BackupError):
            restore_backup(archive, self.dest)

    def test_entrada_sem_campo_mode_assume_padrao_0600(self):
        e = entry("home/sem_modo")
        del e["mode"]
        archive = forge(self.root, [e], {"files/0": b"conteudo"})
        self.assertEqual(verify_backup(archive), [])
        written = restore_backup(archive, self.dest)
        self.assertEqual(len(written), 1)
        self.assertEqual(written[0].read_text(), "conteudo")

    def test_sidecar_com_erro_de_leitura_oserror_vira_problema(self):
        archive = forge(self.root, [entry("home/a")], {"files/0": b"conteudo"})
        real_open = Path.open

        def denied(path, *args, **kwargs):
            if path.name.endswith(".sha256"):
                raise OSError("permissão negada")
            return real_open(path, *args, **kwargs)

        with mock.patch.object(Path, "open", denied):
            problems = verify_backup(archive)
            self.assertTrue(
                any("arquivo .sha256 ilegível: permissão negada" in p for p in problems), problems
            )
            with self.assertRaises(BackupError):
                restore_backup(archive, self.dest)


class CorridaTest(unittest.TestCase):
    """T7: alguém mexe no backup ou no destino entre a conferência e a gravação."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.dest = self.root / "dest"
        self.outside = self.root / "fora"
        self.outside.mkdir()
        (self.root / "b").mkdir()
        entries = [entry("home/a.txt", b"bom")]
        self.archive = forge(self.root, entries, {"files/0": b"bom"})
        hostile = [entry("home/a.txt", b"mau")]
        self.other = forge(self.root / "b", hostile, {"files/0": b"mau"})

    def after(self, name, action):
        """Roda `action` logo depois da função `name` do módulo de backup."""
        real = getattr(backup, name)

        def wrapper(*args, **kwargs):
            result = real(*args, **kwargs)
            action()
            return result

        return mock.patch.object(backup, name, wrapper)

    def before(self, name, action):
        real = getattr(backup, name)

        def wrapper(*args, **kwargs):
            action()
            return real(*args, **kwargs)

        return mock.patch.object(backup, name, wrapper)

    def leftovers(self):
        return list(self.root.rglob(".restore-*"))

    @unittest.skipIf(os.name == "nt", "no Windows não dá para trocar um arquivo aberto")
    def test_backup_trocado_depois_da_conferencia_nao_e_lido(self):
        with self.after("_verify_open", lambda: os.replace(self.other, self.archive)):
            restore_backup(self.archive, self.dest)
        self.assertEqual((self.dest / "home" / "a.txt").read_bytes(), b"bom")

    def test_backup_reescrito_no_lugar_e_recusado(self):
        def rewrite():
            self.archive.write_bytes(self.other.read_bytes())

        with self.after("_verify_open", rewrite):
            with self.assertRaisesRegex(BackupError, "mudou durante a restauração"):
                restore_backup(self.archive, self.dest)
        self.assertFalse((self.dest / "home" / "a.txt").exists())
        self.assertEqual(self.leftovers(), [])

    @unittest.skipUnless(backup.FOLLOWS_NO_LINK, "o sistema não tem dir_fd")
    def test_pasta_trocada_por_link_nao_e_seguida(self):
        def swap():
            (self.dest / "home").symlink_to(self.outside)

        with self.before("_open_folder", swap):
            with self.assertRaisesRegex(BackupError, "não consegui entrar em 'home'"):
                restore_backup(self.archive, self.dest)
        self.assertEqual(list(self.outside.iterdir()), [])

    def test_arquivo_que_apareceu_no_meio_nao_e_apagado(self):
        target = self.dest / "home" / "a.txt"

        def appear():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"do usuario")

        for no_link in {False, backup.FOLLOWS_NO_LINK}:
            with (
                self.subTest(no_link=no_link),
                mock.patch.object(backup, "FOLLOWS_NO_LINK", no_link),
            ):
                target.unlink(missing_ok=True)
                with self.before("_restore_one", appear):
                    with self.assertRaisesRegex(BackupError, "apareceu durante"):
                        restore_backup(self.archive, self.dest)
                self.assertEqual(target.read_bytes(), b"do usuario")
                self.assertEqual(self.leftovers(), [])

    def test_sem_dir_fd_restaura_igual(self):
        with mock.patch.object(backup, "FOLLOWS_NO_LINK", False):
            restore_backup(self.archive, self.dest)
        self.assertEqual((self.dest / "home" / "a.txt").read_bytes(), b"bom")

    def test_link_que_ja_apontava_para_dentro_do_destino_continua_valendo(self):
        (self.dest / "real").mkdir(parents=True)
        try:
            (self.dest / "home").symlink_to(self.dest / "real")
        except (OSError, NotImplementedError):
            self.skipTest("sem link simbólico")
        restore_backup(self.archive, self.dest)
        self.assertEqual((self.dest / "real" / "a.txt").read_bytes(), b"bom")

    def test_o_que_impede_um_item_impede_todos(self):
        entries = [entry("home/a"), entry("home/b/c", member="files/1")]
        archive = forge(self.root, entries, {"files/0": b"conteudo", "files/1": b"conteudo"})

        def folder(base):
            (base / "home" / "b" / "c").mkdir(parents=True)

        def file(base):
            (base / "home").mkdir(parents=True)
            (base / "home" / "b").write_text("do usuario")

        def link(base):
            (base / "home" / "b").mkdir(parents=True)
            (base / "home" / "b" / "c").symlink_to("nada")

        for index, (block, overwrite) in enumerate(
            ((folder, True), (folder, False), (file, True), (file, False), (link, False))
        ):
            with self.subTest(block=block.__name__, overwrite=overwrite):
                dest = self.root / f"d{index}"
                block(dest)
                if overwrite:
                    (dest / "home" / "a").write_text("do usuario")
                before = sorted(dest.rglob("*"))
                with self.assertRaises(BackupError):
                    restore_backup(archive, dest, overwrite)
                self.assertEqual(sorted(dest.rglob("*")), before)
                if overwrite:
                    self.assertEqual((dest / "home" / "a").read_text(), "do usuario")

    def test_falha_ao_mover_nao_deixa_nome_reservado(self):
        with mock.patch("os.replace", side_effect=OSError("disco cheio")):
            with self.assertRaises(OSError):
                restore_backup(self.archive, self.dest)
        self.assertEqual([p for p in self.dest.rglob("*") if p.is_file()], [])


class TamanhoTest(unittest.TestCase):
    """T8: arquivo pequeno em disco que pede memória ou disco sem limite."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root / "dest"

    def assert_refused(self, archive, text):
        problems = verify_backup(archive)
        self.assertTrue(any(text in p for p in problems), problems)
        with self.assertRaisesRegex(BackupError, text):
            restore_backup(archive, self.dest)
        self.assertFalse(self.dest.exists())

    def test_manifesto_gigante(self):
        raw = b" " * (backup.MAX_MANIFEST_BYTES + 1)
        archive = forge(self.root, [], {}, raw_manifest=raw)
        self.assertLess(archive.stat().st_size, 100_000)
        self.assert_refused(archive, "manifesto grande demais")

    def test_cabecalho_estendido_gigante(self):
        info = tarfile.TarInfo("files/1")
        info.pax_headers = {"comment": "a" * (backup.MAX_RUN_BYTES + 1)}
        archive = forge(self.root, [], {info: b""})
        self.assertLess(archive.stat().st_size, 100_000)
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        self.assert_refused(archive, "cabeçalho do backup grande demais")
        self.assertLess(tracemalloc.get_traced_memory()[1], 3 * backup.MAX_RUN_BYTES)

    def test_arquivo_maior_que_o_teto_de_cabecalho_restaura(self):
        data = b"x" * (backup.MAX_RUN_BYTES + 1)
        archive = forge(self.root, [entry("home/a", data)], {"files/0": data})
        restore_backup(archive, self.dest)
        self.assertEqual((self.dest / "home" / "a").stat().st_size, len(data))

    def test_o_maximo_de_arquivos_vazios_cabe_no_teto(self):
        self.assertGreater(backup.MAX_RUN_BYTES, (backup.MAX_FILES + 1) * tarfile.BLOCKSIZE)
        self.assertGreater(backup.MAX_RUN_BYTES, backup.MAX_MANIFEST_BYTES)

    def test_itens_demais(self):
        members = {f"files/{index}": b"" for index in range(5)}
        entries = [entry(f"home/{i}", b"", member=f"files/{i}") for i in range(5)]
        archive = forge(self.root, entries, members)
        with mock.patch.object(backup, "MAX_FILES", 5):
            self.assertEqual(verify_backup(archive), [])
        with mock.patch.object(backup, "MAX_FILES", 4):
            self.assert_refused(archive, "mais de 4 arquivos")

    def test_membro_esparso_nao_e_lido(self):
        # Alguns bytes no disco que o tarfile entregaria como 1 TiB de zeros.
        size = 2**40
        info = tarfile.TarInfo("files/0")
        info.pax_headers = {"GNU.sparse.size": str(size), "GNU.sparse.map": f"{size},0"}
        archive = forge(self.root, [entry("home/a")], {info: b""})
        real, read = tarfile.ExFileObject.read, []

        def counted(handle, *args):
            read.append(1)
            self.assertLess(len(read), 50, "está lendo o conteúdo esparso")
            return real(handle, *args)

        with mock.patch.object(tarfile.ExFileObject, "read", counted, create=True):
            self.assert_refused(archive, "files/0: ausente ou nome inválido")

    def test_mesmo_membro_citado_muitas_vezes_e_lido_uma_vez(self):
        entries = [entry(f"home/{index}") for index in range(50)]
        archive = forge(self.root, entries, {"files/0": b"conteudo"})
        with mock.patch.object(backup, "_member_hash", wraps=backup._member_hash) as hashed:
            self.assertEqual(verify_backup(archive), [])
        self.assertEqual(hashed.call_count, 1)

    def test_sidecar_gigante_le_so_o_comeco(self):
        archive = forge(self.root, [entry("home/a")], {"files/0": b"conteudo"})
        sidecar = archive.with_name(archive.name + ".sha256")
        sidecar.write_text(" " * backup.MAX_SIDECAR_BYTES + sidecar.read_text())
        self.assert_refused(archive, "não confere com o .sha256")

    def test_sem_espaco_no_destino_nao_grava_nada(self):
        archive = forge(self.root, [entry("home/a")], {"files/0": b"conteudo"})
        with mock.patch.object(backup.shutil, "disk_usage", return_value=mock.Mock(free=7)):
            with self.assertRaisesRegex(BackupError, "sem espaço"):
                restore_backup(archive, self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
