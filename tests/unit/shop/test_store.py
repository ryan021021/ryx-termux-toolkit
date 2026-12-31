"""A loja (ADR-0017) com um apt de mentira. O texto do `apt-get -s` é o do apt do Termux."""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ryx.core.outcome import UserError
from ryx.dashboard import panel
from ryx.host import device, hosting
from ryx.modules import store as cli
from ryx.modules import store_base
from ryx.shop import apps, store
from tests.helpers import IS_WINDOWS, make_ctx
from tests.unit.host.test_services import RunitCase

PLAN = """NOTE: This is only a simulation!
Inst libuv [1.50.0] (1.51.0 Termux [aarch64])
Inst dufs (0.43.0 Termux [aarch64])
Conf dufs (0.43.0 Termux [aarch64])
"""


INFO = """Package: nginx
Installed-Size: 1628
Version: 1.31.10
Depends: libandroid-glob, pcre2 (>= 10)
Size: 452516
Description: Lightweight HTTP server
Homepage: https://www.nginx.org

Package: nginx
Version: 1.0
"""


class FakeApt:
    """No lugar de `run_status`: guarda o que foi pedido e responde por programa."""

    def __init__(self, plan=(0, PLAN), packages="ii |bash\nii |nano\nrc |vim\n"):
        self.calls, self.plan, self.packages, self.found = [], plan, packages, (0, "")

    def __call__(self, command, timeout=0.0):
        self.calls.append(command)
        if command[0] == "dpkg-query":
            return 0, self.packages
        return self.plan if "apt-get" in command else self.found


def shop(apt, missing=()):
    return store.Store(apt, lambda name: None if name in missing else f"/bin/{name}")


class CatalogueTest(unittest.TestCase):
    def test_vitrine_sem_repetir_e_com_nome_de_pacote_valido(self):
        self.assertEqual(len(store.CATALOGUE), len(store.APPS))
        for app in store.APPS:
            with self.subTest(app.id):
                self.assertEqual(store.package_name(app.id), app.package)
                self.assertGreater(app.mb, 0)
                self.assertTrue(app.about)

    def test_app_com_pagina_passa_no_validador_e_so_abre_no_aparelho(self):
        web = [app for app in store.APPS if app.web]
        self.assertEqual(len({app.web.port for app in web}), len(web))
        for app in web:
            with self.subTest(app.id):
                self.assertEqual(apps.validate_manifest(store.manifest(app)), [])
                command = " ".join(store.command(app, Path("/home")))
                self.assertNotIn("0.0.0.0", command)  # noqa: S104 - é o que não pode aparecer
                self.assertNotRegex(command, r"[{}]")

    def test_conjuntos_so_tem_app_da_vitrine(self):
        for kit in store.KITS.values():
            with self.subTest(kit.id):
                self.assertEqual(set(kit.apps) - set(store.CATALOGUE), set())
                self.assertEqual(len(set(kit.apps)), len(kit.apps))
        rows = {row["id"]: row for row in store.kits({"ollama"})}
        self.assertEqual((rows["ia"]["missing"], store.kits(None)[0]["missing"]), (1, None))

    def test_so_app_com_pagina_ganha_endereco_de_abrir(self):
        rows = {row["id"]: row for row in store.overview(set(), {})}
        self.assertIsNone(rows["postgresql"]["url"])
        self.assertEqual(rows["postgresql"]["address"], "127.0.0.1:5432")
        self.assertTrue(rows["gitea"]["url"])

    def test_primeira_vez_cria_config_e_senha_e_nunca_mexe_de_novo(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            for app in (x for x in store.APPS if x.web):
                with self.subTest(app.id):
                    store.prepare(app, home)
                    for name, _ in app.web.files:
                        path = store.data_dir(app, home) / name
                        text = path.read_text(encoding="utf-8")
                        self.assertNotRegex(text, r"\{\w+\}")  # todo lugar foi preenchido
                        self.assertNotIn("0.0.0.0", text)  # noqa: S104
                        if not IS_WINDOWS:
                            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                        store.prepare(app, home)
                        self.assertEqual(path.read_text(encoding="utf-8"), text)
            secret = (home / "ryx-apps" / "gotify" / store.SECRET).read_text(encoding="utf-8")
            self.assertGreaterEqual(len(secret), 20)
            base = store.CATALOGUE["postgresql"]
            self.assertEqual(store.prepare(base, home)[0], "initdb")
            made = store.data_dir(base, home) / base.web.made
            made.parent.mkdir()
            made.touch()
            self.assertIsNone(store.prepare(base, home))

    def test_nome_de_fora_nunca_vira_opcao(self):
        for bad in ("--reinstall", "-y", "a b", "a;id", "../x", "", "A", "a\n", "a" * 65):
            with self.subTest(bad), self.assertRaises(UserError):
                store.package_name(bad)
        with self.assertRaises(UserError):
            shop(FakeApt()).search("--config")

    def test_sem_dpkg_fica_desconhecido_e_nao_nao(self):
        self.assertIsNone(shop(FakeApt(), {"dpkg-query"}).installed())
        self.assertTrue(all(x["installed"] is None for x in store.overview(None, {})))
        rows = {x["id"]: x for x in store.overview({"dufs"}, {"dufs": "RUNNING"})}
        self.assertEqual((rows["dufs"]["installed"], rows["dufs"]["service"]), (True, "RUNNING"))
        self.assertTrue(rows["dufs"]["url"].startswith("http://localhost:"))


class PlanTest(unittest.TestCase):
    def test_le_o_que_entra_atualiza_e_sai(self):
        apt = FakeApt()
        found = shop(apt).change("install", "dufs")
        self.assertEqual((found.adds, found.updates, found.drops), (("dufs",), ("libuv",), ()))
        self.assertIn("-s", apt.calls[0])  # só simula
        self.assertEqual(found.lines(), ["  entra: dufs", "  atualiza: libuv"])

    def test_instalado_ignora_o_que_so_deixou_configuracao(self):
        self.assertEqual(shop(FakeApt()).installed(), {"bash", "nano"})

    def test_instalar_que_apagaria_outro_e_recusado(self):
        apt = FakeApt((0, PLAN + "Remv nginx [1.0]\n"))
        with self.assertRaisesRegex(UserError, "apagaria nginx"):
            shop(apt).change("install", "dufs")

    def test_o_que_o_servidor_precisa_nao_sai_nem_por_dependencia(self):
        apt = FakeApt((0, "Remv openssl [3]\nRemv python [3.13]\n"))
        with self.assertRaisesRegex(UserError, "não tiro python"):
            shop(apt).change("remove", "openssl")

    def test_pacote_que_nao_existe_e_apt_mudo(self):
        with self.assertRaisesRegex(UserError, "confira o nome"):
            shop(FakeApt((100, "E: Unable to locate"))).change("install", "naotem")
        with self.assertRaisesRegex(UserError, "não respondeu"):
            shop(lambda *_a, **_k: None).change("install", "dufs")
        with self.assertRaisesRegex(UserError, "só funciona no Termux"):
            shop(FakeApt(), {"pkg"}).change("install", "dufs")

    def test_atualizacao_diz_de_qual_para_qual_e_protege_o_servidor(self):
        found = shop(FakeApt()).updates()
        self.assertEqual(found.versions, (("libuv", "1.50.0", "1.51.0"),))
        with self.assertRaisesRegex(UserError, "openssh"):
            shop(FakeApt((0, "Remv openssh [1]\n"))).updates()
        with self.assertRaisesRegex(UserError, "pkg update"):
            shop(FakeApt((100, ""))).updates()

    def test_peso_soma_as_dependencias_e_nao_inventa(self):
        apt = FakeApt()
        change = store.read_change(PLAN)
        sheet = "Package: {}\nInstalled-Size: {}\nSize: {}\nDescription: a: b\n"
        apt.found = (0, sheet.format("dufs", 4096, 1000) + "\n" + sheet.format("libuv", 900, 500))
        self.assertEqual(shop(apt).weigh(change), (1500, 4096 * 1024))  # atualizar não soma
        apt.found = (0, sheet.format("dufs", 4096, 1000))
        self.assertIsNone(shop(apt).weigh(change))  # falta um: não digo meia conta

    def test_ficha_do_pacote(self):
        apt = FakeApt()
        apt.found = (0, INFO)
        found = shop(apt).info("nginx")
        self.assertEqual((found["version"], found["mb"], found["download_mb"]), ("1.31.10", 1, 1))
        self.assertEqual(found["depends"], ["libandroid-glob", "pcre2"])
        self.assertEqual(store.read_info("Homepage: javascript:x\nSize: ??\n")["site"], None)
        apt.found = (100, "")
        with self.assertRaisesRegex(UserError, "não está no repositório"):
            shop(apt).info("nada")

    def test_busca_poe_o_nome_exato_primeiro_e_ignora_linha_estranha(self):
        apt = FakeApt()
        apt.found = (0, "libgit - x\ngit-lfs - y\ngit - controle\n--mau - z\n")
        found = shop(apt).search("git")
        self.assertEqual([name for name, _ in found], ["git", "libgit", "git-lfs"])
        self.assertEqual(apt.calls[-1][-2:], ["--", "git"])
        shop(apt).search("c++")
        self.assertEqual(apt.calls[-1][-1], re.escape("c++"))


class CommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ctx, self.lines = make_ctx(Path(tmp.name), termux=True)
        self.apt, self.ran = FakeApt(), []
        real = store.Store
        done = mock.Mock(returncode=0)
        for patch in (
            mock.patch.object(cli.store, "Store", lambda: real(self.apt, lambda n: f"/bin/{n}")),
            mock.patch.object(cli.subprocess, "run", lambda c, **_k: self.ran.append(c) or done),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def ryx(self, action, app, apply=False, yes=False):
        self.lines.clear()
        args = argparse.Namespace(action=action, app=app, apply=apply, yes=yes)
        return cli.run(args, self.ctx), "\n".join(self.lines)

    def test_so_instala_com_apply_e_yes(self):
        for apply, yes in ((False, False), (True, False), (False, True)):
            self.assertIn("[simulação]", self.ryx("install", "dufs", apply, yes)[1])
        self.assertEqual(self.ran, [])
        _, out = self.ryx("install", "dufs", True, True)
        self.assertEqual(self.ran, [["pkg", "install", "-y", "dufs"]])
        self.assertIn("ryx store serve dufs", out)

    def test_sem_espaco_nao_baixa(self):
        self.apt.found = (0, "\n\n".join(
            f"Package: {name}\nInstalled-Size: 4000000\nSize: 9" for name in ("dufs", "libuv")
        ))  # fmt: skip
        full = mock.Mock(free=3 * 1024**3)
        with (
            mock.patch.object(cli.appdata.shutil, "disk_usage", return_value=full),
            self.assertRaisesRegex(UserError, "falta espaço"),
        ):
            self.ryx("install", "dufs", True, True)
        self.assertEqual(self.ran, [])

    def test_conjunto_instala_so_o_que_falta(self):
        self.apt.packages += "ii |ollama\n"
        args = argparse.Namespace(action="kit", kit="ia", apply=False, yes=False)
        cli.run(args, self.ctx)
        self.assertEqual(self.ran, [])
        args.apply = args.yes = True
        cli.run(args, self.ctx)
        self.assertEqual(self.ran, [["pkg", "install", "-y", "aichat"]])

    def test_conjunto_sobe_inteiro_e_um_que_falha_nao_segura_os_outros(self):
        kit, ups = store.KITS["nuvem"], []
        self.apt.packages += "".join(f"ii |{app.package}\n" for app in kit.served)
        args = argparse.Namespace(action="kit", kit="nuvem", serve=True, apply=False, yes=False)

        def serve(_ctx, one):
            ups.append((one.app, one.apply, one.yes))
            if one.app == "syncthing":
                raise UserError("não subiu")
            return 0

        with (
            mock.patch.object(store_base, "seat", lambda _c, app: app),
            mock.patch.object(cli, "_serve", serve),
        ):
            self.assertEqual(cli.run(args, self.ctx), 0)
            self.assertEqual((ups, self.ran), ([], []))  # só simulou
            self.assertIn("127.0.0.1:8092", "\n".join(self.lines))
            args.apply = True
            cli.run(args, self.ctx)
            self.assertEqual(ups, [])  # sem o --yes também não
            args.yes = True
            self.assertEqual(cli.run(args, self.ctx), 1)
        self.assertEqual([x[0] for x in ups], ["sftpgo", "syncthing", "shiori"])
        self.assertIn("A sua nuvem: 2 de 3 no ar", self.lines)
        self.assertIn("faltou: Syncthing", self.lines[-1])

    def test_conjunto_de_terminal_nao_sobe_e_porta_ocupada_para_antes_de_baixar(self):
        args = argparse.Namespace(action="kit", kit="terminal", serve=True, apply=True, yes=True)
        with self.assertRaisesRegex(UserError, "só de terminal"):
            cli.run(args, self.ctx)
        args.kit = "nuvem"
        with (
            mock.patch.object(store_base, "seat", side_effect=UserError("porta ocupada")),
            self.assertRaisesRegex(UserError, "porta ocupada"),
        ):
            cli.run(args, self.ctx)
        self.assertEqual(self.ran, [])

    def test_conta_de_quantos_do_conjunto_estao_no_ar(self):
        rows = {x["id"]: x for x in store.kits(set(), {"sftpgo": "RUNNING", "shiori": "STOPPED"})}
        self.assertEqual((rows["nuvem"]["up"], rows["nuvem"]["serves"]), (1, 3))
        self.assertEqual((rows["terminal"]["up"], rows["terminal"]["serves"]), (0, 0))
        self.assertIsNone(store.kits(set())[0]["up"])

    def test_fonte_so_liga_com_as_duas_confirmacoes_e_nao_passa_na_frente_do_termux(self):
        prefix = self.ctx.paths.home / "usr"
        folder = prefix / "etc" / "apt" / "sources.list.d"
        folder.mkdir(parents=True)
        pinned = prefix / "etc" / "apt" / "preferences.d" / cli.sources.PIN
        seen = []

        def pkg(_ctx, verb, *options):
            seen.append((verb, *options))
            if verb == "install":
                self.assertTrue(pinned.exists())  # antes de a lista chegar
                (folder / "tur.list").write_text("deb x")
                self.apt.packages += "ii |tur-repo\n"
            elif verb == "uninstall":
                (folder / "tur.list").unlink()

        def ask(power, go=True):
            args = argparse.Namespace(
                action="source", source="comunidade", power=power, apply=go, yes=go
            )
            return cli.run(args, self.ctx)

        with (
            mock.patch.object(cli.store, "prefix", lambda: str(prefix)),
            mock.patch.object(store_base, "pkg", side_effect=pkg),
        ):
            ask("on", go=False)
            self.assertEqual((seen, pinned.exists()), ([], False))
            ask("on")
            self.assertEqual(seen, [("install", "-y", "tur-repo"), ("update",)])
            self.assertIn("Pin-Priority: 400", pinned.read_text())
            ask("on")
            self.assertEqual(len(seen), 2)
            self.apt.plan = (0, "Remv tur-repo [1.0]\n")
            ask("off")
            self.assertFalse(pinned.exists())
            (folder / "x11.list").write_text("deb à mão")
            args = argparse.Namespace(
                action="source", source="grafico", power="off", apply=True, yes=True
            )
            with self.assertRaisesRegex(UserError, "à mão"):
                cli.run(args, self.ctx)

    def test_atualizar_confere_de_novo_com_a_lista_nova(self):
        def update(action="update", go=True):
            args = argparse.Namespace(action=action, apply=go, yes=go)
            return cli.run(args, self.ctx)

        update("updates", False)
        update(go=False)
        self.assertEqual(self.ran, [])
        with mock.patch.object(cli, "_refresh", return_value=[]) as refresh:
            self.assertEqual(update(), 0)
        refresh.assert_called_once_with(self.ctx, {"libuv"})
        self.assertEqual([x[1] for x in self.ran], ["update", "upgrade"])
        self.ran.clear()
        self.apt.plan = (0, "Remv python [3.13]\n")  # a lista nova tiraria o python
        with self.assertRaisesRegex(UserError, "não tiro python"):
            update()
        self.assertEqual([x[1] for x in self.ran], ["update"])

    def test_atualizacao_diaria_so_liga_com_as_duas_confirmacoes(self):
        args = argparse.Namespace(action="auto", power="on", apply=True, yes=False)
        cli.run(args, self.ctx)
        self.assertFalse(cli.upkeep.nightly(self.ctx.paths, cli.upkeep.UPDATE)["on"])
        args.yes = True
        cli.run(args, self.ctx)
        self.assertTrue(cli.upkeep.nightly(self.ctx.paths, cli.upkeep.UPDATE)["on"])

    def test_preparo_que_falha_fica_de_lado(self):
        folder = self.ctx.paths.home / "app"
        (folder / "banco").mkdir(parents=True)
        with (
            mock.patch.object(cli.subprocess, "run", return_value=mock.Mock(returncode=1)),
            self.assertRaisesRegex(UserError, "banco-incompleto"),
        ):
            cli._first_time(["initdb"], folder, "banco")
        self.assertFalse((folder / "banco").exists())

    def test_banco_conta_como_vivo_quando_a_porta_aceita(self):
        base = store.CATALOGUE["valkey"]
        with mock.patch.object(device, "port_open", side_effect=[True, False]):
            self.assertTrue(store.healthy(base, 0))
            self.assertFalse(store.healthy(base, 0))

    def test_instalado_nao_repete_e_ausente_nao_sai(self):
        self.assertIn("já está instalado", self.ryx("install", "nano", True, True)[1])
        self.assertIn("não está instalado", self.ryx("remove", "dufs", True, True)[1])
        self.assertEqual(self.ran, [])


@unittest.skipIf(IS_WINDOWS, "runit só existe no Termux")
class ServeTest(RunitCase):
    def setUp(self):
        super().setUp()
        self.ctx, self.lines = make_ctx(self.root, termux=True)
        self.apt = apt = FakeApt(packages="ii |dufs\n")
        real, self.answer = store.Store, True
        for patch in (
            mock.patch.object(hosting, "runit", lambda _c, _s=None: self.unit),
            mock.patch.object(cli.store, "Store", lambda: real(apt, lambda n: f"/bin/{n}")),
            mock.patch.object(store, "healthy", lambda _app: self.answer),
            mock.patch.object(device, "port_open", lambda port: port in self.busy),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.busy: set[int] = set()

    def serve(self, app, apply=True, yes=True, action="serve"):
        self.lines.clear()
        args = argparse.Namespace(action=action, app=app, apply=apply, yes=yes)
        return cli.run(args, self.ctx), "\n".join(self.lines)

    def test_simula_depois_fica_no_ar_e_liga_sozinho(self):
        self.assertIn("[simulação]", self.serve("dufs", yes=False)[1])
        self.assertEqual(self.unit.names(), [])
        self.assertFalse((self.ctx.paths.home / "ryx-apps").exists())
        code, out = self.serve("dufs")
        self.assertEqual((code, self.unit.info("dufs").state), (0, "RUNNING"))
        self.assertTrue(self.unit.info("dufs").enabled)
        self.assertIn("respondeu", out)

    def test_desinstalar_tira_do_ar_antes_e_guarda_os_dados(self):
        self.serve("dufs")
        folder = self.ctx.paths.home / "ryx-apps" / "dufs"
        (folder / "foto.jpg").write_text("x")
        self.apt.plan = (0, "Remv dufs [0.43.0]\n")
        with mock.patch.object(store_base, "pkg") as pkg:
            self.assertIn("sai do ar primeiro", self.serve("dufs", yes=False, action="remove")[1])
            self.assertEqual((self.unit.names(), pkg.called), (["dufs"], False))
            self.assertEqual(self.serve("dufs", action="remove")[0], 0)
            pkg.assert_called_once_with(self.ctx, "uninstall", "-y", "dufs")
        self.assertEqual(self.unit.names(), [])
        self.assertTrue((folder / "foto.jpg").exists())

    def test_servico_que_a_pessoa_mudou_nao_sai_junto(self):
        self.serve("dufs")
        run = self.unit.root / "dufs" / "run"
        run.write_text(run.read_text() + "# meu\n")
        with (
            mock.patch.object(store_base, "pkg") as pkg,
            self.assertRaisesRegex(UserError, "mudou"),
        ):
            self.serve("dufs", action="remove")
        pkg.assert_not_called()

    def test_instala_e_poe_no_ar_de_uma_vez(self):
        self.apt.packages = "ii |bash\n"

        def pkg(_ctx, *_command):
            self.apt.packages += "ii |dufs\n"

        def install(app, yes=True):
            self.lines.clear()
            args = argparse.Namespace(action="install", app=app, serve=True, apply=True, yes=yes)
            return cli.run(args, self.ctx), "\n".join(self.lines)

        with mock.patch.object(store_base, "pkg", side_effect=pkg) as run:
            self.assertIn("depois sobe em 127.0.0.1:5001", install("dufs", yes=False)[1])
            with self.assertRaisesRegex(UserError, "não tem página"):
                install("micro")
            run.assert_not_called()
            self.assertEqual((install("dufs")[0], run.call_count), (0, 1))
            self.assertEqual(self.unit.info("dufs").state, "RUNNING")
            self.assertEqual((install("dufs")[0], run.call_count), (0, 1))  # já estava

    def test_porta_de_outro_programa_leva_o_app_para_uma_livre(self):
        self.busy = {5001}
        self.assertIn("já é de outro programa", self.serve("dufs", yes=False)[1])
        self.assertEqual(store.ports(self.ctx.paths), {})
        out = self.serve("dufs")[1]
        port = store.ports(self.ctx.paths)["dufs"]
        self.assertIn(port, store.SPARE)
        self.assertIn(f"127.0.0.1:{port}", out)
        self.assertIn(f"--port {port} ", (self.unit.root / "dufs" / "run").read_text())
        rows = {x["id"]: x for x in store.overview({"dufs"}, {}, chosen={"dufs": port})}
        self.assertEqual(rows["dufs"]["url"], f"http://localhost:{port}")
        self.busy = set()  # o outro fechou: o app continua onde estava
        self.unit.remove("dufs")
        self.serve("dufs")
        self.assertEqual(store.ports(self.ctx.paths), {"dufs": port})

    def test_porta_presa_na_config_nao_muda_sozinha(self):
        self.apt.packages = "ii |forgejo\n"
        app = store.CATALOGUE["forgejo"]
        self.busy = {app.web.port}
        self.serve("forgejo")
        port = store.ports(self.ctx.paths)["forgejo"]
        ini = store.data_dir(app, self.ctx.paths.home) / "app.ini"
        self.assertIn(f"HTTP_PORT = {port}\n", ini.read_text())
        self.unit.remove("forgejo")
        self.busy = {port}
        with self.assertRaisesRegex(UserError, "config"):
            self.serve("forgejo")

    def test_porta_anotada_estranha_e_ignorada(self):
        place = self.ctx.paths.state_dir / "loja.json"
        place.parent.mkdir(parents=True, exist_ok=True)
        for bad in ("", "[]", '{"ports": 3}', '{"ports": {"dufs": 22, "x": 8701, "caddy": "a"}}'):
            place.write_text(bad)
            self.assertEqual(store.ports(self.ctx.paths), {})

    def test_pacote_que_traz_servico_com_o_mesmo_nome_nao_atrapalha(self):
        self.apt.packages = "ii |transmission\n"
        theirs = self.unit.root / "transmission"
        theirs.mkdir()
        (theirs / "run").write_text("#!/bin/sh\n")
        self.assertEqual(self.serve("transmission")[0], 0)
        self.assertEqual(self.unit.info("transmission-ryx").state, "RUNNING")
        self.assertEqual((theirs / "run").read_text(), "#!/bin/sh\n")
        self.assertEqual(store.by_service("transmission-ryx").id, "transmission")

    def outsider(self, fails=False):
        """Instala o Node-RED com um npm de mentira. Devolve (código, saída)."""

        def build(paths, app_id, item, _run, _prefix):
            if fails:
                raise UserError("o npm não instalou")
            place = cli.outside.root(paths) / f".novo-{app_id}-x"
            place.mkdir(parents=True)
            sheet = {"version": item.version, "python": cli.outside._python()}
            (place / cli.outside.RECEIPT).write_text(json.dumps(sheet))
            return place

        self.lines.clear()
        args = argparse.Namespace(
            action="install", app="node-red", serve=True, apply=True, yes=True
        )
        with (
            mock.patch.object(cli.outside, "build", side_effect=build),
            mock.patch.object(store_base, "pkg") as pkg,
        ):
            code = cli.run(args, self.ctx)
        self.packed = [call.args[1:] for call in pkg.call_args_list]
        return code, "\n".join(self.lines)

    def test_programa_de_fora_instala_sobe_e_sai(self):
        code, out = self.outsider()
        self.assertEqual((code, self.unit.info("node-red").state), (0, "RUNNING"), out)
        self.assertEqual(self.packed, [("install", "-y", "nodejs", "npm")])
        folder = store.data_dir(store.CATALOGUE["node-red"], self.ctx.paths.home)
        self.assertIn("uiPort: 1880", (folder / "settings.js").read_text())
        self.assertIn("respondeu", self.serve("node-red")[1])
        self.serve("node-red", action="remove")
        self.assertEqual((self.unit.names(), store.programs(self.ctx.paths)), ([], {}))
        self.assertTrue((folder / "settings.js").exists())

    def test_versao_nova_que_nao_responde_volta_com_os_dados(self):
        self.outsider()
        paths, app = self.ctx.paths, store.CATALOGUE["node-red"]
        sheet = cli.outside.root(paths) / "node-red" / cli.outside.RECEIPT
        sheet.write_text('{"version": "5.0.0"}')
        note = store.data_dir(app, paths.home) / "fluxos.json"
        note.write_text("antes")
        self.assertIn("node-red", store.programs(paths))

        def answer(_app):
            note.write_text("mudado pela nova")
            return False

        with (
            mock.patch.object(store, "healthy", side_effect=answer),
            self.assertRaisesRegex(UserError, "voltei a anterior"),
        ):
            self.outsider()
        self.assertEqual(cli.outside.version(paths, "node-red"), "5.0.0")
        self.assertEqual(note.read_text(), "antes")
        self.assertEqual(self.unit.info("node-red").state, "RUNNING")
        self.assertEqual(self.outsider()[0], 0)
        self.assertEqual(cli.outside.version(paths, "node-red"), app.outside.version)

    def test_copia_e_volta_param_e_ligam_o_app(self):
        def ask(action, **more):
            self.lines.clear()
            args = argparse.Namespace(action=action, app="dufs", apply=True, yes=True, **more)
            return cli.run(args, self.ctx), "\n".join(self.lines)

        self.serve("dufs")
        file = self.ctx.paths.home / "ryx-apps" / "dufs" / "nota.txt"
        file.write_text("antes")
        before = self.unit.info("dufs").pid
        self.assertEqual(ask("copy")[0], 0)
        self.assertNotEqual(self.unit.info("dufs").pid, before)
        self.assertEqual(self.unit.info("dufs").state, "RUNNING")
        (first,) = cli.appdata.copies(self.ctx.paths, "dufs")
        file.write_text("depois")
        self.assertEqual(ask("restore", copy=first.name)[0], 0)
        self.assertEqual(file.read_text(), "antes")
        self.assertEqual(self.unit.info("dufs").state, "RUNNING")
        undo = cli.appdata.copies(self.ctx.paths, "dufs")[0]
        ask("restore", copy=undo.name)
        self.assertEqual(file.read_text(), "depois")
        self.assertIn(first.name, ask("copies")[1])

    def test_copia_que_falha_nao_deixa_o_app_parado(self):
        self.serve("dufs")
        with (
            mock.patch.object(cli.appdata, "save", side_effect=UserError("disco")),
            self.assertRaisesRegex(UserError, "disco"),
        ):
            cli.run(argparse.Namespace(action="copy", app="dufs", apply=True, yes=True), self.ctx)
        self.assertEqual(self.unit.info("dufs").state, "RUNNING")

    def test_atualizado_so_religa_o_que_estava_no_ar(self):
        self.serve("dufs")
        before = self.unit.info("dufs").pid
        self.assertEqual(cli._refresh(self.ctx, {"syncthing"}), [])
        self.assertEqual(self.unit.info("dufs").pid, before)
        self.assertEqual(cli._refresh(self.ctx, {"dufs"}), [])
        self.assertNotEqual(self.unit.info("dufs").pid, before)
        self.answer = False
        self.assertEqual(cli._refresh(self.ctx, {"dufs"}), ["Dufs"])

    def test_no_ar_sem_responder_nao_vira_sucesso(self):
        self.answer = False
        code, out = self.serve("dufs")
        self.assertEqual(code, 1)
        self.assertIn("ainda não respondeu", out)

    def test_recusas(self):
        with self.assertRaisesRegex(UserError, "instale antes"):
            self.serve("syncthing")
        with self.assertRaisesRegex(UserError, "não tem página"):
            self.serve("micro")
        self.assertEqual(self.unit.names(), [])


class ManifestTest(unittest.TestCase):
    def test_app_da_pagina_e_do_celular_nao_leva_endereco_de_fora(self):
        path = Path(cli.__file__).parents[1] / "static" / "app.webmanifest"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual((data["start_url"], data["display"]), (panel.HOME, "standalone"))
        # O Android entrega ao ícone todo http://127.0.0.1 dentro do alcance, em qualquer porta: com
        # a raiz, a volta do login do Codex abria duas vezes, e a segunda mostrava erro.
        self.assertEqual(data["scope"], panel.HOME)
        self.assertTrue(all(x["url"].startswith(panel.HOME + "#") for x in data["shortcuts"]))
        self.assertNotIn("http", json.dumps(data))


if __name__ == "__main__":
    unittest.main()
