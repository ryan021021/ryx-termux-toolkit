"""O roteiro de `scripts/testar-mesh-em-casa.py`, com o teste no lugar das duas pessoas.

O caminho inteiro roda entre dois network namespaces (precisa de root), e o "desligue o Wi-Fi" é o
cabo virtual solto de verdade. Não conta como aparelho real.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import suppress
from pathlib import Path

from tests.helpers import REPO
from tests.integration import test_mvp_lan as lan

SCRIPT = REPO / "scripts" / "testar-mesh-em-casa.py"


def _load():
    spec = importlib.util.spec_from_file_location("testar_mesh_em_casa", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Screen:
    """Um lado do teste: lê a tela e digita."""

    def __init__(self, case: unittest.TestCase, argv: list[str], env: dict[str, str]) -> None:
        self.case, self.text, self.seen = case, "", 0
        self.proc = subprocess.Popen(
            argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, encoding="utf-8",
        )  # fmt: skip
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        case.addCleanup(self.close)

    def _read(self) -> None:
        while chunk := self.proc.stdout.read(1):
            self.text += chunk

    def expect(self, words: str, seconds: float = 60) -> None:
        end = time.monotonic() + seconds
        while (at := self.text.find(words, self.seen)) < 0:
            if time.monotonic() > end or (
                self.proc.poll() is not None and not self.reader.is_alive()
            ):
                self.case.fail(f"não apareceu {words!r}:\n{self.text}")
            time.sleep(0.02)
        self.seen = at + len(words)

    def type(self, line: str = "") -> None:
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def after(self, words: str) -> str:
        return self.text.split(words, 1)[1].split("\n", 1)[0].strip()

    def finish(self, code: int) -> None:
        self.proc.wait(timeout=60)
        self.reader.join(10)
        self.case.assertEqual(self.proc.returncode, code, self.text)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        self.reader.join(10)
        self.proc.stdin.close()
        self.proc.stdout.close()


class CardTest(unittest.TestCase):
    def setUp(self):
        self.script = _load()
        self.data = {"lado": "envia", "id": "a" * 16, "chave": "ssh-ed25519 AAAA"}

    def test_cartao_quebrado_em_linhas_continua_valendo(self):
        card = self.script.make_card(self.data)
        self.assertEqual(self.script.read_card(f" {card[:20]}\r\n{card[20:]} ", "envia"), self.data)

    def test_cartao_cortado_alterado_ou_do_lado_errado_e_recusado(self):
        card = self.script.make_card(self.data)
        extra = self.script.make_card({**self.data, "host": "10.0.0.1"})
        typed = self.script.make_card({**self.data, "id": 5})
        for text in ("", "oi", card[:-1], card.replace(".", ".x", 1), extra, typed):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.script.read_card(text, "envia")
        with self.assertRaises(ValueError):
            self.script.read_card(card, "recebe")


@unittest.skipUnless(sys.platform == "linux", "network namespace só existe no Linux")
class HomeScriptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        lan.MvpLanTest.setUpClass()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ryx-casa-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.a = lan.Node(self, "a", lan.IP_A, lan.SRC)
        self.b = lan.Node(self, "b", lan.IP_B, lan.SRC)
        self.a.net("veth", str(self.b.holder.pid))
        for node in (self.a, self.b):
            node.net("address", node.ip)
        python = [sys.executable, str(SCRIPT)]
        self.phone = Screen(self, self.a.inside(*python, "recebe", "--ip", lan.IP_A), self.a.env)
        self.pc = Screen(self, self.b.inside(*python, "envia"), self.b.env)

    def exchange(self) -> None:
        for screen in (self.phone, self.pc):
            screen.expect("Cole aqui o cartão")
        cards = [
            next(line for line in screen.text.splitlines() if line.startswith("RYX1."))
            for screen in (self.phone, self.pc)
        ]
        self.phone.type(cards[1])
        self.pc.type(cards[0])
        for screen in (self.phone, self.pc):
            screen.expect("Digite os 6 últimos")

    def leftovers(self) -> list[str]:
        return [
            str(p)
            for n in (self.a, self.b)
            for p in n.home.iterdir()
            if p.name != "ryx-verificacao"
        ]

    def sshd_alive(self) -> list[str]:
        """Processos sshd que ainda vivem na rede do nó A."""
        space, found = os.readlink(f"/proc/{self.a.holder.pid}/ns/net"), []
        for proc in Path("/proc").glob("[0-9]*"):
            with suppress(OSError):  # terminou enquanto líamos
                if os.readlink(proc / "ns" / "net") == space:
                    name = (proc / "comm").read_text().strip()
                    found += [name] if name.startswith("sshd") else []
        return found

    def test_roteiro_inteiro_com_a_rede_solta_no_meio(self):
        phone, pc = self.phone, self.pc
        self.exchange()
        mark = "Impressão digital DESTE aparelho: "
        phone.type(pc.after(mark)[-6:])
        pc.type(phone.after(mark)[-6:])
        phone.expect("MESH1-5 (recebe): PASS")
        pc.expect("Quando o OUTRO disser que pareou")
        pc.type()
        for number, word in ((1, "Liberado"), (2, "só espere")):
            pc.expect(f"PAUSA {number}")
            phone.type()
            phone.expect(word)
            pc.type()
        phone.expect("DESLIGUE O WI-FI")
        phone.type()  # apertou Enter sem desligar: o roteiro percebe
        phone.expect("ainda está ligado")
        self.a.net("down")
        phone.type()
        phone.expect("MESH1-9 (recebe): PASS")
        pc.expect("já desligado")
        pc.type()
        pc.expect("PAUSA 3")
        self.a.net("up")
        phone.type()
        phone.expect("Rede de volta")
        pc.type()
        for number, word in ((4, "Aperte Enter no OUTRO"), (5, "revogado")):
            pc.expect(f"PAUSA {number}")
            phone.type()
            phone.expect(word)
            pc.type()
        pc.expect("FIM")
        phone.type()
        pc.finish(0)
        phone.finish(0)
        # A conexão cortada não pode deixar sessão viva depois do teste.
        lan.wait_for(lambda: not self.sshd_alive(), "as sessões do sshd acabarem")
        for node, side, steps in (
            (self.a, "recebe", (5, 6, 7, 9, 10, 11, 12)),
            (self.b, "envia", (5, 6, 8, 9, 10, 11, 12)),
        ):
            report = node.home / "ryx-verificacao" / f"relatorio-mesh-{side}.txt"
            lines = [x for x in report.read_text(encoding="utf-8").splitlines() if "RESULTADO" in x]
            self.assertEqual(
                [x.split(":")[0] + x.split(":")[1][:5] for x in lines],
                [f"RESULTADO MESH1-{n} ({side}) PASS" for n in steps],
            )
        self.assertEqual(self.leftovers(), [])

    def test_digital_errada_nao_pareia_e_nada_sobra(self):
        self.exchange()
        self.phone.type("errada")
        self.phone.finish(1)
        self.assertIn("MESH1-5 (recebe): FAIL", self.phone.text)
        self.assertIn("nada foi pareado", self.phone.text)
        self.pc.type(self.phone.after("Impressão digital DESTE aparelho: ")[-6:])
        self.pc.expect("Quando o OUTRO disser")
        self.pc.type()
        self.pc.expect("não alcancei o outro aparelho")
        self.pc.finish(1)
        self.assertEqual(self.leftovers(), [])


if __name__ == "__main__":
    unittest.main()
