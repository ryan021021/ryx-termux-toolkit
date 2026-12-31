"""O app Android: o que ele pede, o que baixa e o preparo que entrega ao Termux.

O app inteiro só se prova num aparelho; aqui ficam as partes que dão para conferir sem um.
"""

import hashlib
import http.server
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from ryx.ai import accounts
from ryx.dashboard import panel
from ryx.network import panel_app
from tests.helpers import REPO

APP = REPO / "apps" / "android"
JAVA = {p.stem: p.read_text("utf-8") for p in (APP / "java").rglob("*.java")}
SCRIPT = (APP / "assets" / "preparar.sh").read_text("utf-8")
NS = "{http://schemas.android.com/apk/res/android}"


class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.root = ET.parse(APP / "AndroidManifest.xml").getroot()  # noqa: S314

    def test_pede_so_o_que_usa(self):
        asked = {item.get(NS + "name") for item in self.root.iter("uses-permission")}
        self.assertEqual(asked, {
            "android.permission.INTERNET",
            "android.permission.REQUEST_INSTALL_PACKAGES",
            "android.permission.FOREGROUND_SERVICE",
            "android.permission.FOREGROUND_SERVICE_SPECIAL_USE",
            "android.permission.CAMERA",  # ler o QR code do computador (ADR-0034)
            "com.termux.permission.RUN_COMMAND",
        })  # fmt: skip

    def test_camera_so_para_o_painel_e_sem_ela_o_app_instala(self):
        lens = [i for i in self.root.iter("uses-feature") if "camera" in i.get(NS + "name")]
        self.assertEqual([i.get(NS + "required") for i in lens], ["false"])
        main = (APP / "java/mesh/kraken/app/Main.java").read_text(encoding="utf-8")
        ask = main.split("void onPermissionRequest(")[1].split("@Override")[0]
        self.assertLess(ask.index("PANEL.equals(ask.getOrigin()"), ask.index("ask.grant("))
        self.assertIn("RESOURCE_VIDEO_CAPTURE.equals(wants[0])", ask)
        self.assertNotIn("AUDIO", ask)

    def test_so_a_tela_abre_de_fora(self):
        for kind in ("activity", "service", "receiver", "provider"):
            for item in self.root.iter(kind):
                name = item.get(NS + "name")
                self.assertEqual(item.get(NS + "exported"), str(name == ".Main").lower(), name)

    def test_sem_criptografia_so_neste_aparelho(self):
        root = ET.parse(APP / "res" / "xml" / "rede.xml").getroot()  # noqa: S314
        self.assertEqual(root.find("base-config").get("cleartextTrafficPermitted"), "false")
        self.assertEqual([item.text for item in root.iter("domain")], ["127.0.0.1"])


class CodeTest(unittest.TestCase):
    def test_o_painel_e_na_porta_do_painel(self):
        self.assertIn(f'PANEL = "http://127.0.0.1:{panel_app.PORT}"', JAVA["Main"])

    def test_endereco_de_fora_e_so_https(self):
        for name, text in JAVA.items():
            for url in re.findall(r"http://[^\"]*", text):
                self.assertTrue(url.replace("\\", "").startswith("http://127.0.0.1"), (name, url))

    def test_o_painel_nao_alcanca_o_celular(self):
        self.assertNotIn("addJavascriptInterface", JAVA["Main"])
        for off in ("setAllowFileAccess(false)", "setAllowContentAccess(false)"):
            self.assertIn(off, JAVA["Main"])

    def test_abrir_programa_so_com_toque_e_nome_simples(self):
        main = JAVA["Main"]
        self.assertIn("if (ask.isForMainFrame() && ask.hasGesture()) program(ask.getUrl());", main)
        self.assertIn('name.matches("[a-z]{2,16}")', main)
        for name in accounts.PROGRAMS:
            self.assertRegex(name, r"\A[a-z]{2,16}\Z")
        calls = re.findall(r"Termux\.show\(([^)]*)\)", main)
        self.assertEqual(calls, [
            'this, "ryx", "accounts", "login", name, "--apply", "--yes"',
            'this, "ryx", "accounts", "open", name',
        ])  # fmt: skip

    def test_app_novo_atualiza_o_servidor_uma_vez_por_versao(self):
        self.assertIn('!updating && knows("preparado") && Termux.allowed(this)', JAVA["Main"])
        self.assertIn("if (ran) done(app);", JAVA["Prepare"])

    def test_o_app_se_apresenta_ao_painel(self):
        self.assertIn(f'" {panel.APP_AGENT}1"', JAVA["Main"])

    def test_o_termux_tem_soma_fixa(self):
        self.assertIn("https://github.com/termux/termux-app/releases/download/", JAVA["Engine"])
        self.assertEqual(len(set(re.findall(r'"([0-9a-f]{64})"', JAVA["Engine"]))), 4)


@unittest.skipIf(
    os.name == "nt" or not (shutil.which("curl") and shutil.which("sha256sum")),
    "precisa de sh, curl e sha256sum",
)
class PrepareScriptTest(unittest.TestCase):
    """O script roda de verdade, num Termux de mentira: casa, PREFIX e programas de teste."""

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home, self.prefix = self.base / "casa", self.base / "com.termux" / "files" / "usr"
        web = self.base / "web" / "x"
        for folder in (self.home, self.prefix / "bin", self.prefix / "tmp",
                       self.prefix / "share" / "termux-services", web):  # fmt: skip
            folder.mkdir(parents=True)
        self.prefix.joinpath("bin", "sh").symlink_to(shutil.which("sh"))
        self.calls = self.base / "chamadas"
        # O contêiner do Termux não tem /bin/sh, e o shell passaria direto para o programa de verdade.
        real_sh = shutil.which("sh")
        for name in ("am", "sv", "git", "python", "termux-reload-settings"):
            fake = self.prefix / "bin" / name
            fake.write_text(f'#!{real_sh}\necho "{name} $*" >> "{self.calls}"\n', "utf-8")
            fake.chmod(0o755)
        self.package = self.base / "web" / "x" / "kraken.tgz"
        with tarfile.open(self.package, "w:gz") as pack:
            pack.add(REPO / "LICENSE", "LICENSE")
        self.asked = asked = []

        class Web(http.server.SimpleHTTPRequestHandler):
            def __init__(inner, *args):  # noqa: N805
                super().__init__(*args, directory=str(self.base / "web"))

            def do_GET(inner):  # noqa: N802, N805
                asked.append(inner.path)
                super().do_GET()

            def log_message(inner, *_args):  # noqa: N805
                """O pedido de andamento dá 404 aqui, e está tudo bem."""

        self.web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Web)
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.port = self.web.server_port

    def prepare(self, version="1 a", digest=None, panel=None):
        digest = digest or hashlib.sha256(self.package.read_bytes()).hexdigest()
        text = SCRIPT.replace("@ENDERECO@", f"127.0.0.1:{self.port}/x").replace("@SOMA@", digest)
        text = text.replace("@VERSAO@", version)
        text = text.replace(f":{panel_app.PORT}/;", f":{panel or self.port}/;")
        text = text.replace(f":{panel_app.PORT}/ &&", f":{panel or self.port}/ &&")
        text = text.replace("sleep 1", "sleep 0")
        env = {"HOME": str(self.home), "PREFIX": str(self.prefix),
               "PATH": f"{self.prefix / 'bin'}:{os.environ['PATH']}"}  # fmt: skip
        return subprocess.run(
            ["sh"], input=text, capture_output=True, text=True, env=env, timeout=60, check=False
        )

    @property
    def settings(self):
        return self.home / ".termux" / "termux.properties"

    def test_prepara_do_zero_e_conta_o_andamento(self):
        done = self.prepare()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.settings.read_text(), "allow-external-apps = true\n")
        self.assertEqual((self.home / "ryx-app" / ".kraken").read_text(), "1 a\n")
        self.assertIn("server always --apply --yes", self.calls.read_text())
        steps = [path for path in self.asked if "/passo/" in path]
        self.assertEqual(steps, [f"/x/passo/{n}" for n in (1, 2, 3, 4)])
        self.assertEqual(list((self.prefix / "tmp").iterdir()), [])

    def test_versao_nova_guarda_a_anterior(self):
        self.prepare("1 a")
        self.assertEqual(self.prepare("2 b").returncode, 0)
        self.assertEqual((self.home / "ryx-app" / ".kraken").read_text(), "2 b\n")
        self.assertEqual((self.home / "ryx-app.anterior" / ".kraken").read_text(), "1 a\n")

    def test_versao_nova_que_nao_sobe_volta_para_a_anterior(self):
        self.prepare("1 a")
        up = f"curl -s -m 3 -o /dev/null http://127.0.0.1:{panel_app.PORT}/ && return 0"
        self.assertEqual(SCRIPT.count(up), 1)
        only_old = SCRIPT.replace(up, 'grep -q "^1 " "$HOME/ryx-app/.kraken" && return 0')
        with mock.patch(f"{__name__}.SCRIPT", only_old):
            done = self.prepare("2 b")
        self.assertEqual(done.returncode, 1)
        self.assertIn("Voltei para a anterior, que está no ar", done.stderr)
        self.assertEqual((self.home / "ryx-app" / ".kraken").read_text(), "1 a\n")
        self.assertEqual((self.home / "ryx-app.falhou" / ".kraken").read_text(), "2 b\n")
        self.assertEqual(self.prepare("3 c").returncode, 0)  # e a próxima entra normalmente

    def test_religa_o_bot_do_kraken_e_nao_mexe_no_servico_dos_outros(self):
        services = self.prefix / "var" / "service"
        for name, line in (("bot", "ryx-app/src"), ("agentes", "outro programa"), ("meu", "x")):
            (services / name).mkdir(parents=True)
            (services / name / "run").write_text(f"#!/bin/sh\n# {line}\n")
        fake = self.prefix / "bin" / "sv"
        fake.write_text(fake.read_text() + 'echo "run: $2"\n')
        self.assertEqual(self.prepare().returncode, 0)
        again = re.findall(r"sv restart \S*/(\w+)$", self.calls.read_text(), re.M)
        self.assertEqual(again, ["painel", "guarda", "bot"])

    def test_pacote_trocado_nao_entra(self):
        self.prepare("1 a")
        done = self.prepare("2 b", digest="0" * 64)
        self.assertEqual(done.returncode, 1)
        self.assertIn("Parei: o pacote veio incompleto", done.stderr)
        self.assertEqual((self.home / "ryx-app" / ".kraken").read_text(), "1 a\n")

    def test_config_da_pessoa_continua(self):
        self.settings.parent.mkdir()
        old = "# meu\nallow-external-apps=false\nbell-character=ignore"
        self.settings.write_text(old)
        self.assertEqual(self.prepare().returncode, 0)
        kept = "# meu\nbell-character=ignore\nallow-external-apps = true\n"
        self.assertEqual(self.settings.read_text(), kept)
        copy = self.settings.with_name("termux.properties.antes-do-kraken")
        self.assertEqual(copy.read_text(), old)

    def test_ryx_de_outra_pessoa_nao_e_tocado(self):
        other = self.prefix / "bin" / "ryx"
        other.write_text("#!/bin/sh\n")
        done = self.prepare()
        self.assertEqual(done.returncode, 1)
        self.assertIn("já existe outro comando ryx", done.stderr)
        self.assertEqual(other.read_text(), "#!/bin/sh\n")

    def test_servidor_que_nao_sobe_nao_vira_pronto(self):
        done = self.prepare(panel=1)
        self.assertEqual(done.returncode, 1)
        self.assertIn("o servidor ainda não respondeu", done.stderr)
        self.assertNotIn("Pronto", done.stdout)

    def test_linha_cortada_nao_faz_nada(self):
        for part in range(200, len(SCRIPT) - 12, 397):
            env = {"HOME": str(self.home), "PREFIX": str(self.prefix), "PATH": "/usr/bin:/bin"}
            subprocess.run(["sh"], input=SCRIPT[:part], capture_output=True, text=True, env=env,
                           timeout=20, check=False)  # fmt: skip
            self.assertEqual(list(self.home.iterdir()), [], part)

    def test_fora_do_termux_para(self):
        self.prefix = self.base / "outro"
        done = self.prepare()
        self.assertEqual(done.returncode, 1)
        self.assertIn("só roda dentro do Termux", done.stderr)


if __name__ == "__main__":
    unittest.main()
