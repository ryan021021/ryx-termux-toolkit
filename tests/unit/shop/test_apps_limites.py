"""Testes que faltavam na T125 (revisão cruzada do CHEFE, 07/11): limites e 3 defeitos."""

import copy
import unittest

from ryx.shop import apps

BASE = {
    "id": "filebrowser",
    "name": "File Browser",
    "version": "2.31.0",
    "kind": "download",
    "source": {"url": "https://example.com/fb.tar.gz", "sha256": "a" * 64},
    "bind": "127.0.0.1",
    "port": 8081,
    "data_dir": "ryx-apps/filebrowser",
    "service": {"name": "filebrowser", "run": ["filebrowser", "-p", "8081"]},
    "route": {"path_prefix": "/filebrowser"},
    "health": {"path": "/health", "expect_status": 200, "timeout_s": 5},
    "uninstall": {"remove_dirs": ["ryx-apps/filebrowser"]},
    "personal_data": False,
}


def erros(mudar):
    manifesto = copy.deepcopy(BASE)
    mudar(manifesto)
    return apps.validate_manifest(manifesto)


def com(**campos):
    return erros(lambda m: m.update(campos))


def com_id(nome):
    """Troca o id e deixa data_dir, service e remove_dirs coerentes: só a regra do id decide."""

    def mudar(m):
        m["id"] = nome
        m["service"]["name"] = nome
        m["data_dir"] = "ryx-apps/" + nome
        m["uninstall"]["remove_dirs"] = ["ryx-apps/" + nome]

    return erros(mudar)


def com_data_dir(caminho):
    """Só o data_dir muda (remove_dirs vazio): a recusa tem de vir da regra do data_dir."""

    def mudar(m):
        m["data_dir"] = caminho
        m["uninstall"]["remove_dirs"] = []

    return erros(mudar)


class LimitesTest(unittest.TestCase):
    def test_base_e_valida(self):
        self.assertEqual(erros(lambda m: None), [])

    def test_porta_nos_limites(self):
        for ok in (1024, 65535):
            self.assertEqual(com(port=ok), [], ok)
        for ruim in (1023, 65536, 0, True, 8081.0, "8081"):
            self.assertTrue(com(port=ruim), ruim)

    def test_status_de_saude_nos_limites(self):
        def saude(valor):
            return erros(lambda m: m["health"].update(expect_status=valor))

        for ok in (100, 599):
            self.assertEqual(saude(ok), [], ok)
        for ruim in (99, 600, True, 200.0):
            self.assertTrue(saude(ruim), ruim)

    def test_timeout_de_saude_nos_limites(self):
        def saude(valor):
            return erros(lambda m: m["health"].update(timeout_s=valor))

        for ok in (1, 60):
            self.assertEqual(saude(ok), [], ok)
        for ruim in (0, 61, True, "5"):
            self.assertTrue(saude(ruim), ruim)

    def test_campo_extra_em_cada_bloco_e_na_raiz(self):
        self.assertTrue(com(extra=1))
        for bloco in ("source", "service", "route", "health", "uninstall"):
            self.assertTrue(erros(lambda m, b=bloco: m[b].update(extra=1)), bloco)

    def test_package_em_download_e_kind_invalido(self):
        self.assertTrue(com(package="filebrowser"))
        self.assertTrue(com(kind="docker"))

    def test_kind_termux_pkg(self):
        def pkg(**mudar):
            def f(m):
                del m["source"]
                m.update(kind="termux-pkg", package="filebrowser")
                m.update(mudar)

            return erros(f)

        self.assertEqual(pkg(), [])
        for ruim in ("", "Fil e", "-x", 7, None):
            self.assertTrue(pkg(package=ruim), repr(ruim))
        self.assertTrue(pkg(package="ok\n"))
        self.assertTrue(pkg(source={"url": "https://example.com/x", "sha256": "a" * 64}))

    def test_id_so_de_3_a_32_caracteres(self):
        for ok in ("abc", "a" * 32, "a-1"):
            self.assertEqual(com_id(ok), [], ok)
        for ruim in ("ab", "a" * 33, "Abc", "1abc", "-abc", "ab_c", "abc\n"):
            self.assertTrue(com_id(ruim), repr(ruim))

    def test_sha256_com_quebra_de_linha_no_fim_nao_passa(self):
        self.assertTrue(erros(lambda m: m["source"].update(sha256="a" * 64 + "\n")))

    def test_sha256_exato(self):
        for ruim in ("a" * 63, "a" * 65, "A" * 64, "g" * 64, "", None):
            self.assertTrue(erros(lambda m, r=ruim: m["source"].update(sha256=r)), repr(ruim))

    def test_url_https_precisa_de_host(self):
        for ruim in ("https://", "https:///x", "http://example.com/x", "ftp://example.com/x", ""):
            self.assertTrue(erros(lambda m, r=ruim: m["source"].update(url=r)), ruim)

    def test_data_dir_dentro_da_pasta_do_app(self):
        for ok in ("ryx-apps/filebrowser", "ryx-apps/filebrowser/dados"):
            self.assertEqual(com_data_dir(ok), [], ok)
        for ruim in (
            "ryx-apps/filebrowser/../outro",
            "ryx-apps/../x",
            "/ryx-apps/filebrowser",
            "ryx-apps/outro",
            "ryx-apps",
            "dados",
        ):
            self.assertTrue(com_data_dir(ruim), ruim)

    def test_remove_dirs_dentro_do_data_dir(self):
        def remover(lista):
            return erros(lambda m: m["uninstall"].update(remove_dirs=lista))

        self.assertEqual(remover(["ryx-apps/filebrowser/cache", "ryx-apps/filebrowser"]), [])
        for ruim in (
            ["ryx-apps/filebrowser/../../x"],
            ["/ryx-apps/filebrowser"],
            ["ryx-apps/outro"],
            ["ryx-apps/filebrowser/../outro"],
            [7],
            "ryx-apps/filebrowser",
        ):
            self.assertTrue(remover(ruim), repr(ruim))

    def test_service_run(self):
        for ruim in ([], ["x", ""], ["x", 1], "x -p 1", None):
            self.assertTrue(erros(lambda m, r=ruim: m["service"].update(run=r)), repr(ruim))

    def test_rotas_e_saude_comecam_com_barra(self):
        self.assertTrue(erros(lambda m: m["route"].update(path_prefix="filebrowser")))
        self.assertTrue(erros(lambda m: m["health"].update(path="health")))

    def test_path_prefix_nao_cobre_o_painel_nem_sobe_pastas(self):
        for ruim in ("/", "//", "/../x", "/a/../b", "/a b", "/x\n"):
            self.assertTrue(erros(lambda m, r=ruim: m["route"].update(path_prefix=r)), repr(ruim))

    def test_name_version_e_personal_data(self):
        for ruim in ("", "  ", None, 3):
            self.assertTrue(com(name=ruim), repr(ruim))
            self.assertTrue(com(version=ruim), repr(ruim))
        for ruim in (True, "false", 0, None):
            self.assertTrue(com(personal_data=ruim), repr(ruim))


if __name__ == "__main__":
    unittest.main()
