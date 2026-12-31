"""A janela do computador: juntar um celular pelo código, ver quem está no ar e abrir o painel."""

from __future__ import annotations

import contextlib
import io
import os
import queue
import sys
import threading
import tkinter as tk
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

from ryx.core.outcome import UserError
from ryx.core.registry import Context
from ryx.core.state import StateError
from ryx.desktop import remote
from ryx.network import fleet, invite, joining, qr, vouch
from ryx.network.errors import MeshError

OBSIDIAN, ABYSS, ICE, ACID = "#080D0B", "#164D42", "#E8F0E9", "#9CFF45"
CARD, QUIET, AMBER = "#101A16", "#9DB3A8", "#FFB454"
FONT = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
LOOK_MS = 20_000
HOME = ".kraken-mesh"  # na pasta da pessoa; o instalador diz o mesmo nome
ASK_THERE = "Agora aceite este computador na tela do celular."
KNOWN = (MeshError, UserError, StateError, OSError)


def summary(item: dict[str, Any]) -> str:
    """Uma linha com o que o celular mediu. O que ele não mediu não aparece."""
    if not item["online"]:
        return "Fora do ar. Confira se os dois estão no mesmo Wi-Fi."
    facts, parts = item["facts"], []
    if facts.get("battery_percent") is not None:
        plugged = ", na tomada" if facts.get("charging") else ""
        parts.append(f"bateria {facts['battery_percent']:.0f}%{plugged}")
    if facts.get("mem_available_mb") is not None:
        parts.append(f"{facts['mem_available_mb'] / 1024:.1f} GB de memória livre")
    if facts.get("disk_free_mb") is not None:
        parts.append(f"{facts['disk_free_mb'] / 1024:.0f} GB livres")
    return "No ar" + (": " + ", ".join(parts) if parts else "")


class Window:
    def __init__(self, ctx: Context, root: tk.Tk) -> None:
        self.ctx, self.root = ctx, root
        self._todo: queue.Queue[Callable[[], None]] = queue.Queue()
        self._tunnels: dict[str, remote.Tunnel] = {}
        self._opening: set[str] = set()
        self._seen: dict[str, dict[str, Any]] = {}
        self._looking = False
        self.joining = joining.Joining(ctx)
        root.title("KRAKEN MESH")
        root.configure(bg=OBSIDIAN)
        root.minsize(540, 560)
        root.geometry("580x740")
        icon = resources.files("ryx").joinpath("static", "icone-192.png").read_bytes()
        self._icon = tk.PhotoImage(data=icon)
        self._small = self._icon.subsample(3)
        root.iconphoto(True, self._icon)
        self._draw()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self._pump)
        self.paint()
        self._look()

    # ---- peças -----------------------------------------------------------------------------------

    def _label(
        self, parent: tk.Misc, text: str, size: int = 10, color: str = ICE, **more: Any
    ) -> tk.Label:
        weight = more.pop("weight", "normal")
        label = tk.Label(
            parent, text=text, bg=parent.cget("bg"), fg=color, font=(FONT, size, weight),
            anchor="w", justify="left", **more,
        )  # fmt: skip
        return label

    def _button(self, parent: tk.Misc, text: str, command: Any, main: bool = False) -> tk.Button:
        colors = {"bg": ACID, "fg": OBSIDIAN} if main else {"bg": ABYSS, "fg": ICE}
        button = tk.Button(
            parent, text=text, command=command, relief="flat", bd=0, padx=16, pady=8,
            font=(FONT, 10, "bold" if main else "normal"), cursor="hand2",
            activebackground=ICE, activeforeground=OBSIDIAN, disabledforeground=QUIET,
            highlightthickness=2, highlightbackground=OBSIDIAN, highlightcolor=ICE, **colors,
        )  # fmt: skip
        button.bind("<Return>", lambda _event: button.invoke())
        return button

    def _draw(self) -> None:
        head = tk.Frame(self.root, bg=OBSIDIAN)
        head.pack(fill="x", padx=24, pady=(20, 8))
        tk.Label(head, image=self._small, bg=OBSIDIAN).pack(side="left")
        words = tk.Frame(head, bg=OBSIDIAN)
        words.pack(side="left", padx=14)
        self._label(words, "KRAKEN MESH", 17, weight="bold").pack(fill="x")
        self._label(words, "Os seus celulares, deste computador", 10, QUIET).pack(fill="x")
        self.say = self._label(self.root, "", 10, AMBER, wraplength=500)
        foot = tk.Frame(self.root, bg=CARD, padx=16, pady=14)
        # O pé entra antes da lista: com a janela pequena, quem encolhe é ela.
        foot.pack(side="bottom", fill="x", padx=24, pady=(8, 20))
        self.say.pack(side="bottom", fill="x", padx=24)
        self.list = tk.Frame(self.root, bg=OBSIDIAN)
        self.list.pack(fill="both", expand=True, padx=24, pady=8)
        self.foot = foot
        self._rest()

    def _clear(self) -> None:
        for child in self.foot.winfo_children():
            child.destroy()

    def _rest(self) -> None:
        """O pé da janela parado: juntar mais um, ou chamar o resto da rede."""
        self._clear()
        row = tk.Frame(self.foot, bg=CARD)
        row.pack(fill="x")
        self._button(row, "Conectar um celular", self.offer).pack(side="left")
        if remote.phones(self.ctx.paths):
            more = self._button(row, "Buscar os outros da rede", self.bring)
            more.pack(side="left", padx=(10, 0))

    def _picture(self, code: str) -> tk.Canvas:
        """O QR sempre preto no branco, com a margem que o leitor pede."""
        grid = qr.make(invite.PREFIX + code.replace("-", ""))
        dot, edge = 7, 4
        side = (len(grid) + 2 * edge) * dot
        board = tk.Canvas(self.foot, width=side, height=side, bg="white", highlightthickness=0)
        for y, line in enumerate(grid, edge):
            for x, on in enumerate(line, edge):
                if on:
                    at = (x * dot, y * dot, (x + 1) * dot, (y + 1) * dot)
                    board.create_rectangle(*at, fill="black", width=0)
        return board

    def offer(self) -> None:
        self.tell("")
        self._away(self.joining.offer, self._offered)

    def _offered(self, now: Any, problem: str) -> None:
        if problem:
            self.tell(problem)
            return
        self._clear()
        self._picture(now["code"]).pack(side="left", anchor="n")
        side = tk.Frame(self.foot, bg=CARD)
        side.pack(side="left", fill="both", expand=True, padx=(16, 0))
        self._label(side, "Leia com o celular", 12, weight="bold").pack(fill="x")
        how = "No Kraken do celular: Rede, Conectar um computador. Aponte e aceite na tela dele."
        self._label(side, how, 10, QUIET, wraplength=230).pack(fill="x", pady=(4, 10))
        self._label(side, "Sem câmera, digite lá:", 9, QUIET).pack(fill="x")
        code = now["code"]
        mono = ("Consolas" if sys.platform == "win32" else "monospace", 12)
        for part in (code[:14], code[15:]):
            line = self._label(side, part, 12)
            line.configure(font=mono)
            line.pack(fill="x")
        self.left = self._label(side, "", 9, QUIET)
        self.left.pack(fill="x", pady=(8, 8))
        self._button(side, "Digitar um código daqui", self._typing).pack(anchor="w")
        self._wait()

    def _typing(self) -> None:
        self.joining.close()
        self._clear()
        foot = self.foot
        self._label(foot, "Código que está no celular", 12, weight="bold").pack(fill="x")
        how = "No celular: Kraken, Rede, Juntar outro celular, Mostrar o código."
        self._label(foot, how, 9, QUIET, wraplength=480).pack(fill="x", pady=(2, 8))
        row = tk.Frame(foot, bg=CARD)
        row.pack(fill="x")
        self.code = tk.Entry(
            row, font=("Consolas" if sys.platform == "win32" else "monospace", 13),
            bg=OBSIDIAN, fg=ICE, insertbackground=ICE, relief="flat",
            highlightthickness=1, highlightbackground=ABYSS, highlightcolor=ACID,
        )  # fmt: skip
        self.code.pack(side="left", fill="x", expand=True, ipady=6)
        self.code.bind("<Return>", lambda _event: self.join())
        self.enter = self._button(row, "Juntar", self.join)
        self.enter.pack(side="left", padx=(10, 0))
        self.code.focus_set()

    def paint(self) -> None:
        for child in self.list.winfo_children():
            child.destroy()
        try:
            found = remote.phones(self.ctx.paths)
        except KNOWN as exc:
            self.tell(str(exc))
            return
        if not found:
            text = "Nenhum celular ainda. Toque em Conectar um celular e leia o QR code com ele."
            self._label(self.list, text, 11, QUIET, wraplength=480).pack(fill="x", pady=24)
        for peer_id, peer in found.items():
            card = tk.Frame(self.list, bg=CARD, padx=16, pady=14)
            card.pack(fill="x", pady=(0, 10))
            busy, seen = peer_id in self._opening, self._seen.get(peer_id)
            label = "Abrindo…" if busy else "Abrir painel"
            button = self._button(card, label, lambda key=peer_id: self.visit(key), main=True)
            button.configure(state="disabled" if busy else "normal")
            button.pack(side="right", padx=(12, 0))
            self._label(card, peer["name"], 13, weight="bold").pack(fill="x")
            state = summary(seen) if seen else "Procurando…"
            self._label(card, state, 10, QUIET, wraplength=310).pack(fill="x", pady=(2, 0))

    def tell(self, text: str) -> None:
        self.say.configure(text=text[:1].upper() + text[1:])

    # ---- fora da linha da tela -------------------------------------------------------------------

    def _pump(self) -> None:
        while True:
            try:
                self._todo.get_nowait()()
            except queue.Empty:
                break
        self.root.after(100, self._pump)

    def _away(self, work: Callable[[], Any], then: Callable[[Any, str], None]) -> None:
        """`work` noutra linha; `then(resultado, problema)` de volta na da tela."""

        def go() -> None:
            try:
                result, problem = work(), ""
            except KNOWN as exc:
                result, problem = None, str(exc)
            self._todo.put(lambda: then(result, problem))

        threading.Thread(target=go, daemon=True).start()

    def _look(self) -> None:
        def then(result: Any, _problem: str) -> None:
            self._looking = False
            fresh = {item["id"]: item for item in result or []}
            if fresh != self._seen:
                self._seen = fresh
                self.paint()

        if not self._looking:
            self._looking = True
            self._away(lambda: fleet.look(self.ctx.paths), then)
        self.root.after(LOOK_MS, self._look)

    def visit(self, peer_id: str) -> None:
        if peer_id in self._opening:
            return
        self._opening.add(peer_id)
        self.tell("")
        self.paint()
        tunnel = self._tunnels.get(peer_id)
        if tunnel is None:
            tunnel = remote.Tunnel(self.ctx.paths, peer_id)

        def work() -> None:
            remote.show(self.ctx.paths, peer_id, tunnel.open())

        def then(_result: Any, problem: str) -> None:
            self._opening.discard(peer_id)
            if problem:
                if self._tunnels.pop(peer_id, None) is not None or not tunnel.alive:
                    tunnel.close()
            else:
                self._tunnels[peer_id] = tunnel
            self.tell(problem)
            self.paint()

        self._away(work, then)

    def join(self) -> None:
        code = self.code.get()
        self.enter.configure(state="disabled")

        def then(_result: Any, problem: str) -> None:
            if problem:
                self.enter.configure(state="normal")
                self.tell(problem)
                return
            self.tell(ASK_THERE)
            self._wait()

        self._away(lambda: self.joining.enter(code), then)

    def _wait(self) -> None:
        now = self.joining.state()
        if now["state"] == joining.OFFERING:
            if self.left.winfo_exists():
                self.left.configure(text=f"Vale por mais {now['seconds'] // 60 + 1} min")
            self.root.after(300, self._wait)
            return
        if now["state"] == joining.JOINING:
            where = f"Testando a conexão com {now['name']}." if now["name"] else ASK_THERE
            self.tell(where)
            self.root.after(300, self._wait)
            return
        if now["state"] == joining.IDLE:
            return
        self._rest()
        if now["state"] == joining.JOINED:
            self.tell(now["detail"] or f"{now['name']} conectado.")
            self.paint()
            self.bring()
            self._refresh()
        else:
            self.tell(now["detail"] or "O celular recusou, ou o código venceu. Nada mudou.")

    def bring(self) -> None:
        """Pede a cada celular os outros da rede dele. Quem não deixou aparece com o motivo."""

        def work() -> list[dict[str, str]]:
            said: dict[str, dict[str, str]] = {}
            for peer_id in remote.phones(self.ctx.paths):
                try:
                    rows = vouch.bring(self.ctx, peer_id)
                except MeshError:
                    continue  # fora do ar, ou sem a permissão: a lista de cima já mostra
                for row in rows:
                    if said.get(row["name"], row)["state"] == vouch.REFUSED:
                        said[row["name"]] = row
            return list(said.values())

        def then(result: Any, problem: str) -> None:
            new = [row["name"] for row in result or [] if row["state"] == vouch.NEW]
            shut = [row for row in result or [] if row["state"] == vouch.REFUSED]
            parts = ["Entraram também: " + ", ".join(new) + "."] if new else []
            parts += [f"{row['name']}: {row['detail']}." for row in shut]
            if parts or problem:
                self.tell(problem or " ".join(parts))
            if new:
                self.paint()
                self._refresh()

        self._away(work, then)

    def _refresh(self) -> None:
        def then(result: Any, _problem: str) -> None:
            self._seen = {item["id"]: item for item in result or []}
            self.paint()

        self._away(lambda: fleet.look(self.ctx.paths), then)

    def close(self) -> None:
        self.joining.close()
        for tunnel in self._tunnels.values():
            tunnel.close()
        self.root.destroy()


def run(ctx: Context) -> None:
    if sys.platform == "win32":  # sem isto o Windows estica a janela e o texto sai borrado
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        # Sem nome próprio, a barra de tarefas mostra o ícone do Python.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("KrakenMesh.PC")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise UserError("não há tela neste computador; use: ryx remote open") from exc
    Window(ctx, root)
    root.mainloop()


def launch(main: Callable[..., int], argv: list[str]) -> int:
    """Partida pelo arquivo de um clique: sem terminal, o erro precisa virar janela.

    `main` é a linha de comando, que este grupo não importa.
    A chave e a lista de celulares ficam numa pasta só deste programa, longe de um `ryx` instalado.
    """
    from tkinter import messagebox

    os.environ.setdefault("RYX_HOME", str(Path.home() / HOME))
    said: list[str] = []
    lost = io.StringIO()
    with contextlib.redirect_stderr(lost):  # sem terminal, `sys.stderr` nem existe
        code = main(argv or ["remote", "window"], out=said.append)
    text = "\n".join([*said, lost.getvalue()]).strip()
    if code and sys.stdout is None:
        with contextlib.suppress(tk.TclError):
            messagebox.showerror("KRAKEN MESH", text or "O Kraken não abriu.")
    elif text:
        print(text)
    return code
