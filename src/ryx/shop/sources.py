"""As fontes inteiras da loja (ADR-0032): os repositórios assinados do Termux, por assunto.

Ligar uma fonte é instalar o pacote dela, que o próprio Termux publica e que traz o endereço e a
chave. Quem confere cada download é o apt, por essa chave. Aqui só se lê a lista que ele baixou.
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ryx.core.outcome import UserError
from ryx.core.text import printable

PAGE = 40
MAX_INDEX_BYTES = 64 * 1024 * 1024
NAME_RE = re.compile(r"[a-z0-9][a-z0-9+.-]{0,120}")
PIN = "ryx-fontes"  # em etc/apt/preferences.d


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    about: str
    package: str  # o pacote do Termux que liga a fonte; vazio na principal
    file: str  # o nome do arquivo dela em sources.list.d
    mark: str  # pedaço do nome da lista que o apt guarda
    root: bool = False
    pin: str = ""  # `o=` do Release: perde para as outras quando o nome é o mesmo


SOURCES = (
    Source("termux", "Termux", "A principal, mantida pela equipe do Termux.", "", "",
           "termux-main"),
    Source("grafico", "Termux gráfico", "Programas com janela, da equipe do Termux. Para ver as "
           "janelas é preciso o app Termux:X11.", "x11-repo", "x11.list", "termux-x11"),
    Source("comunidade", "Comunidade (TUR)", "Programas menos comuns, montados e assinados pela "
           "comunidade do Termux.", "tur-repo", "tur.list", "tur-packages",
           pin="Termux-user-repository tur-packages"),
    Source("root", "Termux root", "Para celular com root, da equipe do Termux. Sem root, quase "
           "nada daqui funciona.", "root-repo", "root.list", "termux-root", root=True),
)  # fmt: skip
CATALOGUE = {item.id: item for item in SOURCES}

# Assunto pelo nome e pela descrição que o pacote traz, em inglês. O primeiro que casa vale.
PIECES = "Peças para outros programas"
PIECE_NAME = re.compile(
    r"^(lib|perl-|python-|lua\d*-|ruby-|r-cran|gir|xorg-|xcb|glibc-|texlive-)"
    r"|-(static|dev|dbg|headers|data|cross|libs?)$"
)
PIECE_ABOUT = re.compile(
    r"\b(librar(y|ies)|bindings?|headers?|extension module|static libs?|python module)\b", re.I
)
TOPICS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(rf"\b({words})\b", re.I))
    for name, words in (
        ("Jogos e emuladores", r"games?|emulator|puzzle|chess|tetris|roguelike|doom|quake|arcade|"
         r"solitaire"),
        ("Inteligência artificial", r"llm|ai|machine learning|neural|whisper|inference|"
         r"language models?|speech"),
        ("Segurança", r"security|encrypt\w*|password|crack\w*|exploit|penetration|pentest\w*|"
         r"vulnerabilit\w*|fuzz\w*|forensic\w*|gpg|cipher|firewall|reverse engineering"),
        ("Bancos de dados", r"database|sql|sqlite|postgres\w*|mysql|redis|key-value"),
        ("Servidores e rede", r"server|http|https|dns|proxy|vpn|network\w*|ssh|ftp|smtp|imap|tcp|"
         r"udp|tunnel\w*|wireguard|bittorrent|torrent|irc|mqtt|web|internet|wifi|wi-fi"),
        ("Áudio, vídeo e imagem", r"audio|video|music|sound|mp3|media|images?|photo\w*|jpe?g|png|"
         r"svg|graphics?|ffmpeg|camera|midi|radio|font|3d|player|subtitles?"),
        ("Programar", r"compiler|programming|language|debugger|git|build|linter|ide|sdk|assembler|"
         r"interpreter|javascript|python|rust|golang|java|parser|code|developer\w*|"
         r"version control|kubernetes|docker"),
        ("Texto e documentos", r"editor|text|pdf|markdown|document\w*|spreadsheet|latex|tex|"
         r"dictionary|spell\w*|notes?|csv|json|yaml|xml|viewer"),
        ("Arquivos e backup", r"files?|backup|archiv\w*|compress\w*|sync\w*|disk|filesystem|"
         r"directory|storage|zip|rename"),
        ("Terminal e sistema", r"shell|terminal|command[- ]line|prompt|console|tui|system|"
         r"process\w*|monitor\w*|window manager|desktop|tmux|cli"),
    )
)  # fmt: skip
OTHER = "Outros"
TITLES = (*(title for title, _rule in TOPICS), OTHER, PIECES)


@dataclass(frozen=True)
class Package:
    name: str
    about: str
    mb: int | None
    source: str
    topic: str


def topic(name: str, about: str) -> str:
    if PIECE_NAME.search(name) or PIECE_ABOUT.search(about):
        return PIECES
    text = f"{name}: {about}"
    return next((title for title, rule in TOPICS if rule.search(text)), OTHER)


def on(prefix: Path, source: Source) -> bool:
    return not source.file or (prefix / "etc/apt/sources.list.d" / source.file).is_file()


def _indexes(prefix: Path, source: Source) -> list[Path]:
    if not on(prefix, source):
        return []
    try:
        found = (prefix / "var/lib/apt/lists").glob("*_Packages")
        return sorted(path for path in found if source.mark in path.name)
    except OSError:
        return []


def parse(text: str, source: str) -> Iterable[Package]:
    for sheet in text.split("\n\n"):
        rows: dict[str, str] = {}
        for line in sheet.splitlines():
            key, colon, value = line.partition(": ")
            if colon and key in ("Package", "Description", "Installed-Size"):
                rows.setdefault(key, value.strip())
        name, size = rows.get("Package", ""), rows.get("Installed-Size", "")
        if NAME_RE.fullmatch(name):
            about = printable(rows.get("Description", ""), 200)
            known = size.isascii() and size.isdecimal() and len(size) < 13
            mb = max(1, round(int(size) / 1024)) if known else None
            yield Package(name, about, mb, source, topic(name, about))


_guard = threading.Lock()
_kept: tuple[object, list[Package]] = ((), [])


def packages(prefix: Path) -> list[Package]:
    """Tudo o que as fontes ligadas oferecem, sem repetir nome. Relê só quando a lista muda."""
    global _kept
    files, marks = [], []
    for source in SOURCES:
        for path in _indexes(prefix, source):
            try:
                info = path.stat()
            except OSError:
                continue
            if info.st_size <= MAX_INDEX_BYTES:
                files.append((source.id, path))
                marks.append((str(path), info.st_mtime_ns, info.st_size))
    with _guard:
        if marks and _kept[0] == marks:
            return _kept[1]
        found: dict[str, Package] = {}
        for source_id, path in files:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for item in parse(text, source_id):
                found.setdefault(item.name, item)
        _kept = (marks, sorted(found.values(), key=lambda item: item.name))
        return _kept[1]


def browse(
    items: list[Package], text: str = "", source: str = "", subject: str = "", page: int = 0
) -> dict[str, Any]:
    """Uma página, com a conta de cada assunto dentro do que foi pedido."""
    words = text.lower().split()
    asked = [
        item
        for item in items
        if (not source or item.source == source)
        and all(word in item.name or word in item.about.lower() for word in words)
    ]
    counts = Counter(item.topic for item in asked)
    # Sem escolha, o que só serve a outro programa fica de fora; numa busca, entra no fim.
    shown = [
        item
        for item in asked
        if (item.topic == subject if subject else words or item.topic != PIECES)
    ]
    if words:
        whole = " ".join(words)
        shown.sort(key=lambda x: (x.name != whole, whole not in x.name, x.topic == PIECES, x.name))
    start = max(0, page) * PAGE
    return {
        "total": len(shown),
        "more": len(shown) > start + PAGE,
        "topics": [{"name": name, "count": counts[name]} for name in TITLES if counts[name]],
        "items": shown[start : start + PAGE],
    }


def overview(prefix: Path) -> list[dict[str, object]]:
    counts = Counter(item.source for item in packages(prefix))
    return [
        {
            "id": item.id,
            "name": item.name,
            "about": item.about,
            "root": item.root,
            "fixed": not item.package,
            "on": on(prefix, item),
            "count": counts[item.id] or None,
        }
        for item in SOURCES
    ]


def find(source_id: str) -> Source:
    source = CATALOGUE.get(source_id)
    if source is None or not source.package:
        raise UserError(f"escolha a fonte: {', '.join(x.id for x in SOURCES if x.package)}")
    return source


def pin(prefix: Path, source: Source, active: bool) -> None:
    """Pacote de mesmo nome continua vindo do Termux, mesmo que a comunidade tenha um mais novo."""
    if not source.pin:
        return
    path = prefix / "etc" / "apt" / "preferences.d" / PIN
    if not active:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# posto aqui pela loja do ryx\n"
        f"Package: *\nPin: release o={source.pin}\nPin-Priority: 400\n",
        encoding="utf-8",
        newline="\n",
    )
