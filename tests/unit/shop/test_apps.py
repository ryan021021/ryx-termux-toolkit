import json
import tempfile
import unittest
from pathlib import Path

from ryx.shop import apps


def valid_download_manifest():
    return {
        "id": "filebrowser",
        "name": "File Browser",
        "version": "2.30.0",
        "kind": "download",
        "source": {
            "url": "https://github.com/filebrowser/filebrowser/releases/download/v2.30.0/linux-arm64-filebrowser.tar.gz",
            "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        },
        "bind": "127.0.0.1",
        "port": 8085,
        "data_dir": "ryx-apps/filebrowser/data",
        "service": {
            "name": "filebrowser",
            "run": ["filebrowser", "-r", "ryx-apps/filebrowser/data"],
        },
        "route": {
            "path_prefix": "/files",
        },
        "health": {
            "path": "/health",
            "expect_status": 200,
            "timeout_s": 5,
        },
        "uninstall": {
            "remove_dirs": ["ryx-apps/filebrowser/data"],
        },
        "personal_data": False,
    }


def valid_pkg_manifest():
    m = valid_download_manifest()
    m["id"] = "syncthing"
    m["name"] = "Syncthing"
    m["kind"] = "termux-pkg"
    del m["source"]
    m["package"] = "syncthing"
    m["data_dir"] = "ryx-apps/syncthing"
    m["service"] = {
        "name": "syncthing",
        "run": ["syncthing", "-no-browser", "-home", "ryx-apps/syncthing"],
    }
    m["uninstall"]["remove_dirs"] = ["ryx-apps/syncthing"]
    return m


class ManifestValidationTest(unittest.TestCase):
    def test_manifesto_valido_download_passa(self):
        m = valid_download_manifest()
        errors = apps.validate_manifest(m)
        self.assertEqual(errors, [])

    def test_manifesto_valido_pkg_passa(self):
        m = valid_pkg_manifest()
        errors = apps.validate_manifest(m)
        self.assertEqual(errors, [])

    def test_regra_1_id_invalido_e_campos_ausentes_ou_extras(self):
        # id inválido
        m = valid_download_manifest()
        m["id"] = "123-invalido"
        errors = apps.validate_manifest(m)
        self.assertTrue(any("id" in e for e in errors))

        # id muito curto
        m = valid_download_manifest()
        m["id"] = "ab"
        self.assertTrue(any("id" in e for e in apps.validate_manifest(m)))

        # campo obrigatório ausente
        m = valid_download_manifest()
        del m["version"]
        self.assertTrue(any("version" in e for e in apps.validate_manifest(m)))

        # campo extra desconhecido
        m = valid_download_manifest()
        m["campo_fantasma"] = "valor"
        errs = apps.validate_manifest(m)
        self.assertTrue(any("desconhecido" in e.lower() or "campo_fantasma" in e for e in errs))

    def test_regra_2_source_url_sem_https_e_sha256(self):
        # url sem https
        m = valid_download_manifest()
        m["source"]["url"] = "http://inseguro.com/app.tar.gz"
        self.assertTrue(any("https" in e.lower() for e in apps.validate_manifest(m)))

        # sha256 ausente
        m = valid_download_manifest()
        del m["source"]["sha256"]
        self.assertTrue(any("sha256" in e for e in apps.validate_manifest(m)))

        # sha256 com tamanho ou caracteres invalidos
        m = valid_download_manifest()
        m["source"]["sha256"] = "curto"
        self.assertTrue(any("sha256" in e for e in apps.validate_manifest(m)))

        m = valid_download_manifest()
        # sha256 em maiúsculas deve ser recusado
        m["source"]["sha256"] = "E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855"
        self.assertTrue(any("sha256" in e for e in apps.validate_manifest(m)))

    def test_regra_3_bind_e_porta(self):
        # bind diferente de 127.0.0.1
        m = valid_download_manifest()
        m["bind"] = "0.0.0.0"  # noqa: S104
        self.assertTrue(any("bind" in e.lower() for e in apps.validate_manifest(m)))

        # porta fora da faixa
        m = valid_download_manifest()
        m["port"] = 80
        self.assertTrue(any("port" in e.lower() for e in apps.validate_manifest(m)))

        m = valid_download_manifest()
        m["port"] = 70000
        self.assertTrue(any("port" in e.lower() for e in apps.validate_manifest(m)))

        # porta como string
        m = valid_download_manifest()
        m["port"] = "8085"
        self.assertTrue(any("port" in e.lower() for e in apps.validate_manifest(m)))

    def test_regra_4_data_dir_e_uninstall_remove_dirs(self):
        # data_dir com ..
        m = valid_download_manifest()
        m["data_dir"] = "ryx-apps/filebrowser/../perigo"
        self.assertTrue(any("data_dir" in e for e in apps.validate_manifest(m)))

        # data_dir absoluto
        m = valid_download_manifest()
        m["data_dir"] = "/data/data/ryx-apps/filebrowser"
        self.assertTrue(any("data_dir" in e for e in apps.validate_manifest(m)))

        # data_dir fora de ryx-apps/<id>/
        m = valid_download_manifest()
        m["data_dir"] = "ryx-apps/outro_app"
        self.assertTrue(any("data_dir" in e for e in apps.validate_manifest(m)))

        # uninstall.remove_dirs fora de data_dir
        m = valid_download_manifest()
        m["uninstall"]["remove_dirs"] = ["ryx-apps/filebrowser/fora"]
        errs = apps.validate_manifest(m)
        self.assertTrue(any("uninstall" in e.lower() or "remove_dirs" in e for e in errs))

    def test_regra_5_service_run_e_name(self):
        # service.name diferente do id
        m = valid_download_manifest()
        m["service"]["name"] = "diferente"
        self.assertTrue(any("service.name" in e for e in apps.validate_manifest(m)))

        # service.run como string em vez de lista
        m = valid_download_manifest()
        m["service"]["run"] = "sh run.sh"
        self.assertTrue(any("service.run" in e for e in apps.validate_manifest(m)))

        # service.run com item vazio
        m = valid_download_manifest()
        m["service"]["run"] = ["filebrowser", ""]
        self.assertTrue(any("service.run" in e for e in apps.validate_manifest(m)))

    def test_regra_6_health(self):
        # health sem path com /
        m = valid_download_manifest()
        m["health"]["path"] = "health"
        self.assertTrue(any("health.path" in e for e in apps.validate_manifest(m)))

        # expect_status fora de 100-599
        m = valid_download_manifest()
        m["health"]["expect_status"] = 99
        self.assertTrue(any("expect_status" in e for e in apps.validate_manifest(m)))

        # timeout_s fora de 1-60
        m = valid_download_manifest()
        m["health"]["timeout_s"] = 0
        self.assertTrue(any("timeout_s" in e for e in apps.validate_manifest(m)))

        m = valid_download_manifest()
        m["health"]["timeout_s"] = 61
        self.assertTrue(any("timeout_s" in e for e in apps.validate_manifest(m)))

    def test_regra_7_personal_data_true_recusado(self):
        m = valid_download_manifest()
        m["personal_data"] = True
        errors = apps.validate_manifest(m)
        self.assertTrue(any("personal_data" in e for e in errors))


class LoadManifestTest(unittest.TestCase):
    def test_load_manifest_valido(self):
        m = valid_download_manifest()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "app.json"
            p.write_text(json.dumps(m), encoding="utf-8")
            loaded = apps.load_manifest(p)
            self.assertEqual(loaded["id"], "filebrowser")

    def test_load_manifest_arquivo_inexistente_ou_invalido(self):
        with self.assertRaises(FileNotFoundError):
            apps.load_manifest("caminho/nao/existe/app.json")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "quebrado.json"
            p.write_text("{json quebrado", encoding="utf-8")
            with self.assertRaises(ValueError):
                apps.load_manifest(p)


if __name__ == "__main__":
    unittest.main()
