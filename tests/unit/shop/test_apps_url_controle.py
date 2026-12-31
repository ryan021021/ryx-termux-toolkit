"""T125, 2a rodada (revisão PEER de 27/11): testes que faltavam para a entrega ryx@54935d1.

Achados medidos numa cópia de rascunho (nada tocado no ryx/):
1. `source.url = "https://["` faz `validate_manifest` QUEBRAR (ValueError), em vez de devolver
   a lista de erros — contradiz o ADR-0007 ("o validador devolve a lista de erros").
2. URL com espaço, TAB, CR ou LF é ACEITA quando deveria ser recusada: `urlsplit()` ignora
   `\t\r\n` ao analisar e nunca valida espaço no host; o validador só olha `.scheme` e
   `.hostname`, então o texto original (com o caractere de controle) passa.
3. URL com porta fora de 0-65535 (ex.: `:99999`) é ACEITA: o validador nunca lê `.port`,
   só quem acessa essa propriedade do `urlsplit` dispara a validação de faixa do Python.

Ver `apps-correcao-de-referencia-url.diff` nesta pasta para uma correção que resolve os três
de uma vez (guarda a chamada ao `urlsplit` com try/except e recusa espaço/controle antes).
"""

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


def com_url(valor):
    manifesto = copy.deepcopy(BASE)
    manifesto["source"]["url"] = valor
    return apps.validate_manifest(manifesto)


class UrlControleTest(unittest.TestCase):
    def test_url_https_quebrada_nao_derruba_o_validador(self):
        """O urllib lança ValueError em `https://[`; o validador tem de devolver erro."""
        try:
            erros = com_url("https://[")
        except Exception as e:  # noqa: BLE001 - é exatamente isso que não pode acontecer
            self.fail(
                "validate_manifest não pode lançar excecao para URL malformada "
                f"(ADR-0007: devolve a lista de erros); lançou {type(e).__name__}: {e}"
            )
        self.assertTrue(erros, "URL 'https://[' deveria ser recusada, não aceita")

    def test_url_com_espaco_ou_controle_e_recusada(self):
        ruins = [
            "https://example.com/fb.tar.gz\n",  # LF no fim
            "https://exa\nmple.com/fb.tar.gz",  # LF no meio
            "https://exa\tmple.com/fb.tar.gz",  # TAB no meio
            "https://exa mple.com/fb.tar.gz",  # espaço no host
            "https://example.com/fb.tar.gz\r",  # CR no fim
        ]
        for ruim in ruins:
            self.assertTrue(com_url(ruim), repr(ruim))

    def test_url_com_porta_fora_da_faixa_e_recusada(self):
        for ruim in ("https://example.com:99999/x", "https://example.com:65536/x"):
            self.assertTrue(com_url(ruim), ruim)

    def test_casos_que_ja_passavam_continuam_passando(self):
        """Não é regressão: o que já era aceito/recusado certo antes continua certo."""
        self.assertEqual(com_url("https://example.com/fb.tar.gz"), [])
        for ruim in ("https://", "https:///x", "http://example.com/x", "https://:443/x", ""):
            self.assertTrue(com_url(ruim), ruim)

    def test_revisao_cega_29_11_controle_unicode_userinfo_barra(self):
        """Revisão cega code+security 29/11 (T125-S1..S5): a lista negra deixava passar estes."""
        controles = [0x00, 0x0B, 0x0C, 0x7F, 0xA0, 0x2028, 0x3000, 0x200B]
        ruins = ["https://exa" + chr(c) + "mple.com/x" for c in controles]
        ruins += [
            "https://ex" + chr(0x430) + "mple.com/x",  # homógrafo cirílico
            "https://user:pw@example.com/x",  # credencial na URL
            "https://evil.com@example.com/x",  # userinfo enganoso
            "https://example.com" + chr(0x5C) + "@evil.com/x",  # barra invertida + userinfo
            "https://evil.com" + chr(0x5C) + ".example.com/x",  # barra invertida sozinha
            "https://example.com:0/x",  # porta 0
            "https://example.com:/x",  # porta vazia
        ]
        for ruim in ruins:
            self.assertTrue(com_url(ruim), repr(ruim))
        self.assertEqual(com_url("https://example.com:8443/fb.tar.gz"), [])
        self.assertEqual(com_url("https://xn--exmple-cua.com/x"), [])


if __name__ == "__main__":
    unittest.main()
