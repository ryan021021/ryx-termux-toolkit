"""O terminal em tela cheia: teclas, largura exata, cor e volta ao normal na saída."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from ryx.core.outcome import UserError
from ryx.terminal import term
from ryx.terminal.term import (
    Event,
    Keys,
    Span,
    area,
    big,
    color_mode,
    cut,
    encode,
    fill,
    width,
    wrap,
)
from tests.helpers import IS_WINDOWS, REPO


class KeysTest(unittest.TestCase):
    def read(self, *parts: bytes) -> list[Event]:
        keys = Keys()
        return [event for part in parts for event in keys.feed(part)]

    def test_setas_e_teclas_com_nome(self) -> None:
        names = [event.value for event in self.read(b"\x1b[A\x1bOB\x1b[5~\x1b[Z\r\t\x7f\x03")]
        self.assertEqual(
            names, ["up", "down", "pageup", "backtab", "enter", "tab", "backspace", "quit"]
        )

    def test_letra_acentuada_e_sequencia_cortadas_no_meio(self) -> None:
        self.assertEqual(self.read(b"\xc3", b"\xa7"), [Event("text", "ç")])
        self.assertEqual(self.read(b"\x1b", b"[", b"C"), [Event("key", "right")])

    def test_esc_sozinho_so_vale_depois_da_espera(self) -> None:
        keys = Keys()
        self.assertEqual(keys.feed(b"\x1b"), [])
        self.assertTrue(keys.waiting)
        self.assertEqual(keys.flush(), [Event("key", "escape")])
        self.assertFalse(keys.waiting)

    def test_toque_e_rolagem(self) -> None:
        found = self.read(b"\x1b[<0;5;3M\x1b[<0;5;3m\x1b[<64;1;1M\x1b[<65;1;1M\x1b[<2;1;1M")
        self.assertEqual(
            found,
            [Event("tap", row=2, column=4), Event("wheel", "up"), Event("wheel", "down")],
        )

    def test_texto_colado_nao_vira_tecla(self) -> None:
        found = self.read(b"\x1b[200~um\nq\x1b[31m", b"\x1b[201~")
        self.assertEqual([event.kind for event in found], ["text"])
        self.assertNotIn("\x1b", found[0].value)
        self.assertNotIn("\n", found[0].value)

    def test_lixo_nao_trava_a_leitura(self) -> None:
        self.assertEqual(self.read(b"\x1b[" + b"9" * 60, b"\xff\xfe", b"\x1b[A")[-1].value, "up")


class TextTest(unittest.TestCase):
    def test_largura_e_corte(self) -> None:
        self.assertEqual(width("ação"), 4)
        self.assertEqual(width("日本"), 4)
        self.assertEqual(width("e\u0301"), 1)
        self.assertEqual(cut("tentáculo", 5), "tent…")
        self.assertLessEqual(width(cut("日本日本", 4)), 4)

    def test_linha_sai_sempre_com_a_largura_pedida(self) -> None:
        for text in ("", "curto", "x" * 90, "日本" * 40, "a\x1b[2Jb"):
            line = fill([Span(text), Span(text)], 40, "bg")
            self.assertEqual(sum(width(span.text) for span in line), 40, text)

    def test_texto_de_fora_nao_manda_sequencia(self) -> None:
        out = encode(fill([Span("a\x1b]0;x\x07\x9b2Jb")], 20, "bg"), "true")
        self.assertEqual(out.count("\x1b"), out.count("\x1b["))
        self.assertNotIn("\x9b", out)
        self.assertNotIn("\x07", out)

    def test_quebra_entre_palavras_e_parte_a_que_nao_cabe(self) -> None:
        self.assertEqual(wrap("um dois tres", 8), ["um dois", "tres"])
        self.assertTrue(all(width(row) <= 6 for row in wrap("x" * 20 + " y", 6)))


class ColorTest(unittest.TestCase):
    def test_paleta_e_a_dos_tokens(self) -> None:
        tokens = json.loads((REPO / "assets" / "tokens.json").read_text(encoding="utf-8"))
        self.assertEqual(term.PALETTE, tokens["paleta"])

    def test_modo_de_cor(self) -> None:
        self.assertEqual(color_mode({"NO_COLOR": "1", "COLORTERM": "truecolor"}), "none")
        self.assertEqual(color_mode({"COLORTERM": "truecolor"}), "true")
        self.assertEqual(color_mode({"TERMUX_VERSION": "0.118"}), "true")
        self.assertEqual(color_mode({"TERM": "xterm"}), "256")

    def test_sem_cor_o_escolhido_ainda_se_ve(self) -> None:
        line = [Span("ok", "bg", "accent")]
        self.assertIn("\x1b[0;7m", encode(line, "none"))
        self.assertNotIn("38;", encode(line, "none"))


class DrawingTest(unittest.TestCase):
    def test_letra_grande_tem_tres_linhas_iguais(self) -> None:
        rows = big("KRAKEN MESH 0123456789%")
        self.assertEqual(len(rows), 3)
        self.assertEqual(len({len(row) for row in rows}), 1)

    def test_area_tem_o_tamanho_pedido_com_qualquer_historico(self) -> None:
        for values in ([], [None], [0.0, 100.0], [50.0] * 700, [None, 3.0] * 90):
            rows = area(values, 30, 4, "ok")
            self.assertEqual(len(rows), 4)
            for row in rows:
                self.assertEqual(sum(width(span.text) for span in row), 30)

    def test_leitura_que_falhou_fica_em_branco(self) -> None:
        text = "".join(span.text for span in area([100.0, None, 100.0], 3, 1, "ok")[0])
        self.assertEqual(text, "█ █")


class RequireTest(unittest.TestCase):
    def test_sem_terminal_explica_o_que_fazer(self) -> None:
        with self.assertRaisesRegex(UserError, "ssh -t"):
            term.require(io.StringIO(), io.StringIO(), {"TERM": "xterm"})


@unittest.skipIf(IS_WINDOWS, "pseudoterminal não existe no Windows")
class RealTerminalTest(unittest.TestCase):
    def test_abre_responde_a_tecla_e_devolve_o_terminal(self) -> None:
        import fcntl
        import pty
        import select
        import struct
        import subprocess
        import termios

        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "home").mkdir()
            env = {**os.environ, "TERM": "xterm-256color", "PYTHONPATH": str(REPO / "src"),
                   "HOME": f"{folder}/home", "RYX_HOME": f"{folder}/ryx"}  # fmt: skip
            env.pop("NO_COLOR", None)
            main, child = pty.openpty()
            fcntl.ioctl(child, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 50, 0, 0))
            before = termios.tcgetattr(child)
            process = subprocess.Popen(  # noqa: S603
                [sys.executable, "-m", "ryx", "panel", "--terminal"],
                stdin=child, stdout=child, stderr=child, env=env, start_new_session=True,
            )  # fmt: skip
            seen = b""

            def until(wanted: str, limit: float = 30) -> None:
                nonlocal seen
                end = time.monotonic() + limit
                while wanted.encode() not in seen and time.monotonic() < end:
                    if select.select([main], [], [], 0.2)[0]:
                        seen += os.read(main, 65536)
                self.assertIn(wanted, seen.decode("utf-8", "replace"))

            try:
                until("Para resolver")
                seen = b""
                os.write(main, b"9")
                until("Comece por um pronto")
                os.write(main, b"q")
                until("\x1b[?1049l")
                self.assertEqual(process.wait(30), 0)
                self.assertEqual(termios.tcgetattr(child), before)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                os.close(main)
                os.close(child)


if __name__ == "__main__":
    unittest.main()
