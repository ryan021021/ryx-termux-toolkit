"""A loja: apps do repositório oficial do Termux, instalados pelo `pkg` do próprio Termux.

- A vitrine abaixo é fixa. Fora dela, vale qualquer pacote que o repositório configurado tenha.
- Antes de gravar, o próprio `apt-get` simula: a pessoa vê o que entra, o que atualiza e o que sai.
  Instalação que apagaria outro pacote é recusada, e pacote de que o servidor precisa não sai.
- App com página própria sobe só em 127.0.0.1, com o comando escrito aqui (ADR-0007).
- O Termux não isola um app do outro: o que for instalado enxerga o mesmo que o ryx.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ryx.modules import UserError
from ryx.platform import run_status

PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9+.-]{0,63}")
QUERY_RE = re.compile(r"[\w][\w +.-]{0,59}")
LINE_RE = re.compile(r"(Inst|Remv) (\S+)(?: \[([^\]]*)\])?")
READ_TIMEOUT_S = 60.0
MAX_FOUND = 60
MAX_SAID = 12  # nomes por linha do plano

# Sem estes o celular deixa de ser servidor, ou o próprio ryx para de abrir.
PROTECTED = frozenset(
    "apt bash coreutils dash dpkg openssh python runit termux-am termux-exec termux-keyring "
    "termux-services termux-tools".split()
)

Status = Callable[..., "tuple[int, str] | None"]


@dataclass(frozen=True)
class Web:
    """Como o app fica no ar. `{home}` e `{data}` viram pastas deste aparelho."""

    port: int
    argv: tuple[str, ...]
    health: str = "/"
    note: str = ""


@dataclass(frozen=True)
class App:
    id: str
    name: str
    group: str
    about: str
    mb: int  # espaço depois de instalado, sem as dependências, medido no Termux arm64
    package: str = ""
    start: str = ""  # como abrir no terminal
    web: Web | None = field(default=None)

    def __post_init__(self) -> None:
        object.__setattr__(self, "package", self.package or self.id)


AI, WEB, FILES = "Inteligência artificial", "Servidores e páginas", "Arquivos e mídia"
CODE, DATA, NET = "Programar", "Bancos de dados", "Rede"
SHELL, FUN = "Terminal melhor", "Jogos e diversão"

APPS = (
    App("ollama", "Ollama", AI, "Baixa e roda modelos de IA no próprio celular.", 62,
        start="ollama run qwen3:0.6b", web=Web(11434, ("env", "OLLAMA_HOST=127.0.0.1:11434",
        "ollama", "serve"), note="Modelo grande esquenta o celular e gasta memória.")),
    App("llama-cpp", "llama.cpp", AI, "Motor leve para modelos GGUF, com o llama-server.", 23,
        start="llama-server --help"),
    App("codex", "Codex CLI", AI, "Agente de programação da OpenAI. Usa a sua conta.", 361,
        start="codex"),
    App("aichat", "AIChat", AI, "Conversa no terminal com muitos provedores de IA.", 11,
        start="aichat"),
    App("dufs", "Dufs", WEB, "Manda e baixa arquivos do celular pelo navegador.", 4,
        web=Web(5001, ("dufs", "--bind", "127.0.0.1", "--port", "5001", "--allow-upload",
        "--allow-search", "{data}"), note="Mostra só a pasta do app, em ryx-apps/dufs.")),
    App("syncthing", "Syncthing", WEB, "Sincroniza pastas entre seus aparelhos, sem nuvem.", 34,
        web=Web(8384, ("syncthing", "serve", "--no-browser", "--gui-address=127.0.0.1:8384"),
        "/rest/noauth/health", "Fala com os seus outros aparelhos pela rede.")),
    App("pocketbase", "PocketBase", WEB, "Banco, login e API prontos para o seu app.", 33,
        web=Web(8090, ("pocketbase", "serve", "--http=127.0.0.1:8090", "--dir={data}/pb"),
        "/api/health")),
    App("caddy", "Caddy", WEB, "Servidor de sites moderno.", 57,
        web=Web(8085, ("caddy", "file-server", "--root", "{data}", "--listen", "127.0.0.1:8085",
        "--browse"), note="Publica a pasta ryx-apps/caddy.")),
    App("darkhttpd", "darkhttpd", WEB, "O menor servidor de páginas que existe.", 1,
        web=Web(8086, ("darkhttpd", "{data}", "--port", "8086", "--addr", "127.0.0.1"))),
    App("nginx", "nginx", WEB, "Servidor web e porta de entrada para outros.", 2),
    App("gitea", "Gitea", WEB, "Seu próprio GitHub, no celular.", 124, start="gitea web"),
    App("forgejo", "Forgejo", WEB, "Seu próprio GitHub, mantido pela comunidade.", 123,
        start="forgejo web"),
    App("miniflux", "Miniflux", WEB, "Leitor de notícias. Precisa do PostgreSQL.", 24),
    App("hugo", "Hugo", WEB, "Gera sites completos a partir de texto.", 63, start="hugo help"),
    App("navidrome", "Navidrome", FILES, "O seu Spotify, com as suas músicas.", 70,
        web=Web(4533, ("navidrome", "--address", "127.0.0.1", "--port", "4533", "--musicfolder",
        "{data}/musicas", "--datafolder", "{data}/dados"), "/ping",
        "Ponha as músicas em ryx-apps/navidrome/musicas.")),
    App("jellyfin-server", "Jellyfin", FILES, "O seu Netflix, com os seus vídeos.", 110),
    App("ffmpeg", "FFmpeg", FILES, "Converte e corta qualquer vídeo ou áudio.", 38,
        start="ffmpeg -help"),
    App("mpv", "mpv", FILES, "Toca áudio e vídeo pelo terminal.", 5, start="mpv --help"),
    App("rclone", "rclone", FILES, "Liga o celular a Google Drive, S3 e outros.", 86,
        start="rclone config"),
    App("restic", "restic", FILES, "Backup criptografado e rápido.", 51, start="restic help"),
    App("aria2", "aria2", FILES, "Baixador com várias conexões e torrent.", 3,
        start="aria2c --help"),
    App("transmission", "Transmission", FILES, "Cliente de torrent.", 13),
    App("croc", "croc", FILES, "Manda arquivo de um aparelho para outro com um código.", 22,
        start="croc --help"),
    App("yazi", "Yazi", FILES, "Gerenciador de arquivos em tela cheia.", 31, start="yazi"),
    App("ncdu", "ncdu", FILES, "Mostra o que está enchendo o disco.", 1, start="ncdu"),
    App("chafa", "Chafa", FILES, "Mostra imagem dentro do terminal.", 1, start="chafa --help"),
    App("neovim", "Neovim", CODE, "Editor de código rápido, com plugins.", 32, start="nvim"),
    App("micro", "micro", CODE, "Editor simples, com os atalhos de sempre.", 14, start="micro"),
    App("gh", "GitHub CLI", CODE, "Pull request, issue e repositório pelo terminal.", 42,
        start="gh auth login"),
    App("lazygit", "lazygit", CODE, "Git em tela cheia, sem decorar comando.", 21,
        start="lazygit"),
    App("golang", "Go", CODE, "Linguagem Go, para compilar no celular.", 219, start="go version"),
    App("rust", "Rust", CODE, "Linguagem Rust e o cargo.", 572, start="cargo --version"),
    App("ruby", "Ruby", CODE, "Linguagem Ruby.", 45, start="irb"),
    App("php", "PHP", CODE, "Linguagem PHP, para sites.", 80, start="php -v"),
    App("uv", "uv", CODE, "Projetos e pacotes Python em segundos.", 34, start="uv --help"),
    App("proot-distro", "Linux completo", CODE, "Instala Debian ou Ubuntu dentro do Termux.", 2,
        start="proot-distro list"),
    App("postgresql", "PostgreSQL", DATA, "Banco de dados completo.", 30,
        start="initdb --help"),
    App("mariadb", "MariaDB", DATA, "Banco compatível com o MySQL.", 193),
    App("sqlite", "SQLite", DATA, "Banco num arquivo só.", 2, start="sqlite3 --help"),
    App("redis", "Redis", DATA, "Memória rápida para filas e cache.", 4,
        start="redis-server --bind 127.0.0.1"),
    App("valkey", "Valkey", DATA, "Continuação livre do Redis.", 5,
        start="valkey-server --bind 127.0.0.1"),
    App("mosquitto", "Mosquitto", NET, "Central de mensagens para casa inteligente.", 1,
        start="mosquitto -p 1883"),
    App("cloudflared", "cloudflared", NET, "Túnel da Cloudflare. Põe na internet o que você abrir.",
        28, start="cloudflared tunnel --help"),
    App("wireguard-tools", "WireGuard", NET, "Ferramentas de VPN. O túnel usa o app do Android.", 1,
        start="wg help"),
    App("tor", "Tor", NET, "Rede anônima.", 29, start="tor --help"),
    App("nmap", "Nmap", NET, "Mostra o que está ligado na sua rede.", 27, start="nmap --help"),
    App("mosh", "Mosh", NET, "SSH que aguenta sinal ruim.", 1, start="mosh --help"),
    App("tmux", "tmux", SHELL, "Várias janelas que continuam abertas.", 1, start="tmux"),
    App("zellij", "Zellij", SHELL, "Janelas com atalhos na tela.", 52, start="zellij"),
    App("fish", "fish", SHELL, "Terminal que completa sozinho.", 34, start="fish"),
    App("starship", "Starship", SHELL, "Linha de comando bonita e informativa.", 9,
        start="starship --help"),
    App("fzf", "fzf", SHELL, "Busca instantânea em qualquer lista.", 6, start="fzf"),
    App("bat", "bat", SHELL, "Mostra arquivo com cores.", 7, start="bat --help"),
    App("zoxide", "zoxide", SHELL, "Entra em pasta digitando um pedaço do nome.", 1),
    App("fastfetch", "fastfetch", SHELL, "Resumo do aparelho com desenho.", 4, start="fastfetch"),
    App("glow", "Glow", SHELL, "Lê Markdown bonito no terminal.", 19, start="glow"),
    App("newsboat", "Newsboat", SHELL, "Notícias por RSS.", 12, start="newsboat"),
    App("weechat", "WeeChat", SHELL, "Conversa por IRC.", 3, start="weechat"),
    App("asciinema", "asciinema", SHELL, "Grava o terminal para mostrar aos outros.", 7,
        start="asciinema --help"),
    App("cmatrix", "cmatrix", FUN, "A chuva verde do Matrix.", 1, start="cmatrix"),
    App("nethack", "NetHack", FUN, "O clássico das masmorras.", 6, start="nethack"),
    App("moon-buggy", "Moon Buggy", FUN, "Pule crateras na Lua.", 1, start="moon-buggy"),
    App("bastet", "Bastet", FUN, "Tetris que escolhe a pior peça.", 1, start="bastet"),
    App("gnugo", "GNU Go", FUN, "Jogue Go contra o celular.", 8, start="gnugo"),
    App("bsd-games", "Jogos clássicos", FUN, "Dezenas de jogos de texto do Unix.", 1),
)  # fmt: skip
CATALOGUE = {app.id: app for app in APPS}


def find(app_id: str) -> App:
    app = CATALOGUE.get(app_id)
    if app is None:
        raise UserError("esse app não está na loja; veja: ryx store list")
    return app


def package_name(raw: str) -> str:
    """App da vitrine pelo id, ou qualquer nome de pacote bem formado."""
    name = CATALOGUE[raw].package if raw in CATALOGUE else raw
    if not PACKAGE_RE.fullmatch(name):
        raise UserError("nome de pacote inválido: use letras minúsculas, números, +, . e -")
    return name


@dataclass(frozen=True)
class Change:
    """O que o apt faria: pacotes que entram, que atualizam e que saem."""

    adds: tuple[str, ...]
    updates: tuple[str, ...]
    drops: tuple[str, ...]

    def lines(self) -> list[str]:
        parts = (("entra", self.adds), ("atualiza", self.updates), ("sai", self.drops))
        return [
            f"  {word}: {', '.join(names[:MAX_SAID])}"
            + (f" e mais {len(names) - MAX_SAID}" if len(names) > MAX_SAID else "")
            for word, names in parts
            if names
        ]


def read_change(out: str) -> Change:
    adds, updates, drops = [], [], []
    for line in out.splitlines():
        match = LINE_RE.match(line)
        if match:
            kind, name, old = match.groups()
            (drops if kind == "Remv" else updates if old is not None else adds).append(name)
    return Change(tuple(adds), tuple(updates), tuple(drops))


class Store:
    def __init__(
        self, status: Status = run_status, which: Callable[[str], str | None] = shutil.which
    ) -> None:
        self._status, self._which = status, which

    def require(self) -> None:
        if self._which("pkg") is None or self._which("apt-get") is None:
            raise UserError("a loja só funciona no Termux, com o pkg")

    def _read(self, *command: str) -> tuple[int, str]:
        found = self._status(["env", "LC_ALL=C", *command], timeout=READ_TIMEOUT_S)
        if found is None:
            raise UserError(f"{command[0]} não respondeu; tente de novo daqui a pouco")
        return found

    def installed(self) -> set[str] | None:
        """Pacotes instalados; None fora de um sistema com dpkg ou se ele não responder."""
        if self._which("dpkg-query") is None:
            return None
        found = self._status(
            ["dpkg-query", "-W", "-f=${db:Status-Abbrev}|${Package}\n"], timeout=READ_TIMEOUT_S
        )
        if found is None or found[0] != 0:
            return None
        rows = (line.partition("|") for line in found[1].splitlines())
        return {name.strip() for state, _, name in rows if state.startswith("ii")}

    def change(self, verb: str, package: str) -> Change:
        """Pergunta ao apt, sem baixar nem gravar nada."""
        self.require()
        code, out = self._read("apt-get", "-s", "-q", verb, package)
        if code != 0:
            raise UserError(
                f"o Termux não tem como fazer isso com {package}; confira o nome na busca, ou "
                "atualize a lista com: pkg update"
            )
        found = read_change(out)
        if verb == "install" and found.drops:
            raise UserError(
                f"instalar {package} apagaria {', '.join(found.drops[:5])}; não faço isso sozinho"
            )
        locked = sorted(PROTECTED & set(found.drops))
        if locked:
            raise UserError(f"não tiro {', '.join(locked)}: o servidor depende disso")
        return found

    def search(self, text: str) -> list[tuple[str, str]]:
        """(pacote, descrição) do repositório configurado no aparelho."""
        if not QUERY_RE.fullmatch(text):
            raise UserError("busque por letras, números, espaço, +, . ou -")
        if self._which("apt-cache") is None:
            raise UserError("a loja só funciona no Termux, com o pkg")
        words = [re.escape(word) for word in text.lower().split()]
        _code, out = self._read("apt-cache", "search", "--", *words)
        rows = [line.partition(" - ") for line in out.splitlines()]
        found = [(name, about) for name, _, about in rows if PACKAGE_RE.fullmatch(name)]
        wanted = text.lower().strip()
        found.sort(key=lambda row: (row[0] != wanted, wanted not in row[0], len(row[0]), row[0]))
        return found[:MAX_FOUND]


def data_dir(app: App, home: Path) -> Path:
    return home / "ryx-apps" / app.id


def command(app: App, home: Path) -> list[str]:
    if app.web is None:
        raise UserError(f"{app.name} não tem página própria; abra pelo terminal")
    places = {"data": str(data_dir(app, home)), "home": str(home)}
    return [part.format_map(places) if "{" in part else part for part in app.web.argv]


def manifest(app: App) -> dict[str, object]:
    """O app no formato do ADR-0007, para o validador conferir."""
    if app.web is None:
        raise UserError(f"{app.name} não tem página própria")
    folder = f"ryx-apps/{app.id}"
    return {
        "id": app.id,
        "name": app.name,
        "version": "repositório do Termux",
        "kind": "termux-pkg",
        "package": app.package,
        "bind": "127.0.0.1",
        "port": app.web.port,
        "data_dir": folder,
        "service": {"name": app.id, "run": command(app, Path("/home"))},
        "route": {"path_prefix": f"/{app.id}"},
        "health": {"path": app.web.health, "expect_status": 200, "timeout_s": 10},
        "uninstall": {"remove_dirs": []},
        "personal_data": False,
    }


def overview(installed: set[str] | None, services: Mapping[str, str]) -> list[dict[str, object]]:
    """A vitrine com o estado de cada app. `installed` None vira desconhecido, nunca "não".

    O endereço usa `localhost`: o cookie do painel é de `127.0.0.1`, e o app aberto não o recebe.
    """
    return [
        {
            "id": app.id,
            "name": app.name,
            "group": app.group,
            "about": app.about,
            "mb": app.mb,
            "installed": None if installed is None else app.package in installed,
            "start": app.start or None,
            "url": f"http://localhost:{app.web.port}" if app.web else None,
            "note": app.web.note if app.web else "",
            "service": services.get(app.id),
        }
        for app in APPS
    ]
