"""Serviços no runit (ADR-0014), com um `sv` falso que guarda estado. O de verdade só no Termux."""

from __future__ import annotations

import os
import tempfile
import unittest
from argparse import Namespace
from dataclasses import replace
from pathlib import Path
from unittest import mock

from ryx.core.commands import build_parser
from ryx.core.outcome import UserError
from ryx.core.registry import MODULE_NAMES, build_registry
from ryx.host import boot, device, hosting, services, sshd
from ryx.modules import server
from ryx.ops import summary
from tests.helpers import IS_WINDOWS, make_ctx, write


class FakeSv:
    """Responde como o `sv` do Termux 0.118 (texto copiado de uma execução real)."""

    def __init__(self, root):
        self.root, self.up, self.pid, self.calls = root, {}, 100, []
        self.crash = set()  # estes trocam de pid a cada consulta
        self.stuck = set()
        self.supervisor = True

    def __call__(self, command, timeout=5.0):
        self.calls.append(command)
        if command == ["service-daemon", "start"]:
            self.supervisor = True
            return 0, ""
        args = command[3:]
        if args[0] == "-w":
            args = args[2:]
        action, name = args
        if not self.supervisor:
            return 1, f"warning: {name}: unable to open supervise/ok: file does not exist"
        if not (self.root / name).is_dir():
            return 1, f"fail: {name}: unable to change to service directory: file does not exist"
        if action == "restart" and name in self.stuck and name in self.up:
            return 1, f"timeout: run: {name}: (pid {self.up[name]}) 13s, got TERM"
        if action == "kill":
            self.up.pop(name, None)
        if action in ("start", "restart"):
            self.pid += 1
            self.up[name] = self.pid
        elif action in ("stop", "down") and name not in self.stuck:
            self.up.pop(name, None)
        if name in self.crash and name in self.up:
            self.up[name] += 1
        if name in self.up:
            return 0, f"run: {name}: (pid {self.up[name]}) 5s; run: log: (pid 7) 9s"
        return 0, f"down: {name}: 3s; run: log: (pid 7) 9s"


class RunitCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.prefix = self.root / "usr"
        (self.prefix / "var" / "service").mkdir(parents=True)
        self.sv = FakeSv(self.prefix / "var" / "service")
        self.unit = services.Runit(
            self.prefix,
            self.sv,
            which=lambda c: c if "/" in c else f"/bin/{c}",
            sleep=lambda _s: None,
        )
        self.home = self.root / "home"
        self.home.mkdir()

    def add(self, name="site"):
        self.unit.create(name, ["/bin/python", "-m", "http.server"], self.home)
        return self.unit.root / name


@unittest.skipIf(IS_WINDOWS, "runit só existe no Termux")
class RunitTest(RunitCase):
    def test_nasce_parado_sem_ligar_sozinho_e_do_ryx(self):
        path = self.add()
        found = self.unit.info("site")
        self.assertEqual((found.state, found.enabled, found.managed), ("STOPPED", False, True))
        self.assertEqual((path / "run").stat().st_mode & 0o777, 0o700)
        self.assertEqual([p.name for p in self.unit.root.iterdir()], ["site"])

    def test_argumento_nunca_vira_shell(self):
        run = self.unit.render("x", ["/bin/echo", "$(id)", "a;b", "it's"], self.home)["run"]
        self.assertIn("exec /bin/echo '$(id)' 'a;b' 'it'\"'\"'s'\n", run)

    def test_liga_para_e_marca(self):
        self.add()
        self.assertEqual(self.unit.act("site", "start").state, "RUNNING")
        self.assertTrue(self.unit.act("site", "enable").enabled)
        self.assertFalse(self.unit.act("site", "disable").enabled)
        self.assertEqual(self.unit.act("site", "stop").state, "STOPPED")

    def test_programa_que_cai_logo_nao_conta_como_ligado(self):
        self.add()
        self.sv.crash.add("site")
        with self.assertRaisesRegex(UserError, "não ficou de pé"):
            self.unit.act("site", "start")
        self.assertEqual(self.unit.info("site").state, "STOPPED")

    def test_quem_nao_para_e_dito(self):
        self.add()
        self.unit.act("site", "start")
        self.sv.stuck.add("site")
        with (
            mock.patch.object(self.unit, "managed", return_value=False),
            self.assertRaisesRegex(UserError, "não parou"),
        ):
            self.unit.act("site", "stop")
        self.assertNotIn("kill", [call[-2] for call in self.sv.calls])

    def test_programa_do_ryx_que_ignora_o_pedido_fecha_a_forca(self):
        self.add()
        old = self.unit.act("site", "start").pid
        self.sv.stuck.add("site")
        self.assertNotEqual(self.unit.act("site", "restart").pid, old)
        self.assertEqual(self.unit.act("site", "stop").state, "STOPPED")
        self.unit.act("site", "start")
        self.unit.remove("site")
        self.assertEqual(self.unit.names(), [])

    def test_liga_o_supervisor_se_estiver_fora(self):
        self.add()
        self.sv.supervisor = False
        self.assertEqual(self.unit.info("site").state, "UNKNOWN")
        self.unit.act("site", "start")
        self.assertIn(["service-daemon", "start"], self.sv.calls)

    def test_nome_ou_acao_de_fora_nao_chega_ao_sv(self):
        for name in ("../sshd", "a b", "", "A", "-x", ".ryx-1", "x" * 33, "a\n"):
            with self.subTest(name), self.assertRaises(UserError):
                self.unit.act(name, "start")
        self.add()
        with self.assertRaises(UserError):
            self.unit.act("site", "exit")
        self.assertEqual(self.sv.calls, [])

    def test_preparo_recusa_o_que_nao_da_para_cadastrar(self):
        self.add()
        bad = [
            ("site", ["python"], self.home),
            ("novo", [], self.home),
            ("novo", ["python", "a\nb"], self.home),
            ("novo", ["python"] * 65, self.home),
            ("novo", ["python"], self.home / "nada"),
        ]
        for name, command, folder in bad:
            with self.subTest(name=name, command=command[:2]), self.assertRaises(UserError):
                self.unit.prepare(name, command, folder)
        self.assertEqual(self.unit.prepare("novo", ["python", "a b"], self.home)[0], "/bin/python")

    def test_so_apaga_o_que_e_seu_e_ninguem_mexeu(self):
        path = self.add()
        self.unit.act("site", "start")
        self.unit.remove("site")
        self.assertEqual(list(self.unit.root.iterdir()), [])
        path = self.add()
        write(path / "run", (path / "run").read_text() + "# mexi\n")
        with self.assertRaisesRegex(UserError, "não foi cadastrado"):
            self.unit.remove("site")
        self.assertTrue(path.exists())
        other = self.add("outro")
        write(other / "meu.txt", "x")
        with self.assertRaisesRegex(UserError, "arquivo seu"):
            self.unit.remove("outro")

    def test_registro_corta_no_fim_e_distingue_ausente(self):
        self.add()
        self.assertIsNone(self.unit.tail("site", 5))
        write(self.unit.logs / "site" / "current", "".join(f"linha {n}\n" for n in range(9999)))
        self.assertEqual(self.unit.tail("site", 2), ["linha 9997", "linha 9998"])
        self.assertTrue(all(x.startswith("linha ") for x in self.unit.tail("site", 9999)))


@unittest.skipIf(IS_WINDOWS, "runit só existe no Termux")
class ServerCommandTest(RunitCase):
    def setUp(self):
        super().setUp()
        self.ctx, self.lines = make_ctx(self.root, termux=True)
        self.ctx = replace(self.ctx, platform=replace(self.ctx.platform, prefix=str(self.prefix)))
        self.home = self.ctx.paths.home
        patcher = mock.patch.object(hosting, "runit", lambda _ctx, _status=None: self.unit)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ryx(self, *argv):
        self.lines.clear()
        parser = build_parser(build_registry(dict.fromkeys(MODULE_NAMES, True)))
        code = server.run(parser.parse_args(["server", *argv]), self.ctx)
        return code, "\n".join(self.lines)

    def test_sem_apply_e_yes_nada_muda(self):
        for extra in ([], ["--apply"], ["--yes"]):
            _, out = self.ryx("create", "site", *extra, "--exec", "python", "app.py", "--apply")
            self.assertIn("[simulação]", out)
            self.assertIn("programa: /bin/python app.py --apply\n", out)
        self.assertEqual(self.unit.names(), [])
        self.add()
        for action in services.ACTIONS:
            with self.subTest(action):
                self.assertIn("[simulação]", self.ryx(action, "site", "--apply")[1])
        self.assertIn("[simulação]", self.ryx("remove", "site", "--apply")[1])
        self.assertEqual((self.unit.info("site").state, self.sv.up), ("STOPPED", {}))

    def test_ciclo_pela_cli(self):
        self.ryx("create", "site", "--apply", "--yes", "--exec", "python", "-m", "http.server")
        self.assertIn("site: ligado", self.ryx("start", "site", "--apply", "--yes")[1])
        self.assertIn('"state": "RUNNING"', self.ryx("list", "--json")[1])
        self.ryx("remove", "site", "--apply", "--yes")
        self.assertEqual(self.unit.names(), [])

    def test_por_no_ar_cadastra_liga_e_nao_toca_no_que_nao_e_do_ryx(self):
        command = hosting.own_command("agents", "run")
        self.assertIn("-P", command)
        notes = ["so aqui"]
        self.assertFalse(hosting.host(self.ctx, "agentes", command, self.home, True, False, notes))
        self.assertIn("  so aqui", self.lines)
        self.assertEqual(self.unit.names(), [])
        for _again in range(2):
            self.assertTrue(hosting.host(self.ctx, "agentes", command, self.home, True, True, []))
        info = self.unit.info("agentes")
        self.assertEqual((info.state, info.enabled), ("RUNNING", True))
        (self.unit.root / "alheio").mkdir()
        write(self.unit.root / "alheio" / "run", "#!/bin/sh\n")
        with self.assertRaisesRegex(UserError, "não é do ryx"):
            hosting.host(self.ctx, "alheio", command, self.home, True, True, [])

    def test_parar_o_sshd_avisa(self):
        (self.unit.root / "sshd").mkdir()
        self.assertIn("ninguém entra por SSH", self.ryx("stop", "sshd")[1])

    def test_registro_sai_sem_segredo_nem_controle(self):
        self.add()
        secret = "sk-" + "a1B2" * 8
        write(self.unit.logs / "site" / "current", f"chave {secret} \x1b[2J\n")
        out = self.ryx("logs", "site")[1]
        self.assertNotIn(secret, out)
        self.assertNotIn("\x1b", out)

    def setup_server(self, runner, apply=True):
        self.lines.clear()
        with (
            mock.patch.object(server.shutil, "which", lambda c: f"/bin/{c}"),
            mock.patch.object(device, "port_open", lambda _p: False),
        ):
            sshd.setup(self.ctx, Namespace(apply=apply, yes=apply), runner=runner)
        return "\n".join(self.lines)

    def test_preparo_sem_chave_nao_tranca_a_pessoa_para_fora(self):
        (self.unit.root / "sshd").mkdir()
        with self.assertRaisesRegex(UserError, "trancaria você"):
            self.setup_server(lambda _c: "")

    def test_preparo_protege_liga_e_repete_sem_mudar(self):
        (self.unit.root / "sshd").mkdir()
        write(self.unit.root / "sshd" / "down", "")
        write(self.home / ".ssh" / "authorized_keys", "ssh-ed25519 AAAA um\n")
        etc = self.prefix / "etc" / "ssh"
        write(etc / "sshd_config", f"Include {etc}/sshd_config.d/*.conf\n")
        write(etc / "sshd_config.d" / "20.conf", "PasswordAuthentication yes\n")
        runner = {("sshd", "-t"): ""}
        ask = lambda command: runner.get(tuple(command))  # noqa: E731
        self.assertIn("[simulação]", self.setup_server(ask, apply=False))
        self.assertFalse((etc / "sshd_config.d" / sshd.DROP_IN).exists())
        self.setup_server(ask)
        self.assertEqual(self.unit.info("sshd").state, "RUNNING")
        self.assertTrue(self.unit.info("sshd").enabled)
        self.assertIn("nada a fazer", self.setup_server(ask))

    def test_config_que_o_sshd_recusa_e_desfeita(self):
        (self.unit.root / "sshd").mkdir()
        write(self.home / ".ssh" / "authorized_keys", "ssh-ed25519 AAAA um\n")
        etc = self.prefix / "etc" / "ssh"
        write(etc / "sshd_config", f"Include {etc}/sshd_config.d/*.conf\n")
        (etc / "sshd_config.d").mkdir()
        with self.assertRaisesRegex(UserError, "desfiz"):
            self.setup_server(lambda _c: None)
        self.assertEqual(list((etc / "sshd_config.d").iterdir()), [])
        self.assertEqual(self.sv.up, {})

    def test_boot_recusa_perfil_pessoal_e_so_tira_o_que_e_do_ryx(self):
        with self.assertRaisesRegex(UserError, "personal"):
            self.ryx("boot", "install", "--apply", "--yes")
        self.ctx.config.values["worker"]["profile"] = "dedicated"
        path = boot.boot_file(self.home, boot.SERVER)
        self.assertIn("[simulação]", self.ryx("boot", "install", "--apply")[1])
        self.assertFalse(path.exists())
        self.ryx("boot", "install", "--apply", "--yes")
        self.assertEqual(boot.inspect(self.home, boot.SERVER), boot.MANAGED)
        self.assertTrue(os.access(path, os.X_OK))
        write(path, path.read_text() + "# mexi\n")
        with self.assertRaisesRegex(UserError, "não mexo"):
            self.ryx("boot", "remove", "--apply")


class OverviewTest(RunitCase):
    def test_fora_do_termux_diz_que_nao_ha_servidor_sem_inventar(self):
        ctx, _ = make_ctx(self.root)
        with mock.patch.object(device, "lan_address", lambda: None):
            found = summary.overview(ctx)
        self.assertFalse(found["supported"])
        self.assertIsNone(found["supervisor"])
        self.assertIsNone(found["address"])
        self.assertEqual(found["services"], [])

    def test_endereco_da_operadora_nao_passa_por_rede_de_casa(self):
        wifi, carrier = "192.168.0.9", "100.72.0.5"
        cases = (
            (None, {}, (None, False)),
            (wifi, {"wlan0": wifi}, (wifi, False)),
            (wifi, {"wlan0": wifi, "rmnet0": carrier}, (wifi, False)),
            (carrier, {"rmnet0": carrier}, (None, True)),
            (carrier, {"ccmni1": carrier}, (None, True)),
            (carrier, {"rmnet0": carrier, "swlan0": "192.168.43.1"}, ("192.168.43.1", False)),
            ("100.64.0.7", {"rmnet0": carrier}, ("100.64.0.7", False)),  # VPN ligada
        )
        for route, names, expected in cases:
            with (
                self.subTest(route=route, names=names),
                mock.patch.object(device, "lan_address", lambda r=route: r),
            ):
                self.assertEqual(device.network(names.get), expected)

    def test_carga_negada_fica_desconhecida(self):
        self.assertIsNone(device.load_percent(self.root / "nada"))

    def test_dica_de_bateria_vale_para_qualquer_marca(self):
        for maker in ("samsung", "Xiaomi", "marca-nova", "", None):
            with self.subTest(maker):
                self.assertIn("Sem restrições", device.battery_tip(lambda _c, m=maker: m))


class SshdIncludeTest(RunitCase):
    """Casos conferidos contra o OpenSSH 9.6: o sshd diz `yes` nos dois."""

    def setUp(self):
        super().setUp()
        self.etc = self.prefix / "etc" / "ssh"
        write(self.etc / "sshd_config", "Include d/*.conf\nPasswordAuthentication no\n")

    def read(self):
        return sshd.read_sshd_settings(self.prefix, lambda _c: None)["passwordauthentication"]

    def test_match_num_incluido_nao_esconde_o_arquivo_seguinte(self):
        write(self.etc / "d" / "10.conf", "Match User x\nX11Forwarding no\n")
        write(self.etc / "d" / "20.conf", "PasswordAuthentication yes\n")
        self.assertEqual(self.read(), "yes")

    def test_include_dentro_de_incluido_e_lido_da_pasta_do_principal(self):
        write(self.etc / "d" / "10.conf", "Include outro.conf\n")
        write(self.etc / "outro.conf", "PasswordAuthentication yes\n")
        self.assertEqual(self.read(), "yes")

    def test_include_em_circulo_termina(self):
        write(self.etc / "d" / "10.conf", "Include d/10.conf\n")
        self.assertEqual(self.read(), "no")
