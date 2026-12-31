"""A loja: apps do repositório oficial do Termux, instalados pelo `pkg` do próprio Termux.

- A vitrine abaixo é fixa. Fora dela, vale qualquer pacote que o repositório configurado tenha.
- Antes de gravar, o próprio `apt-get` simula: a pessoa vê o que entra, o que atualiza e o que sai.
  Instalação que apagaria outro pacote é recusada, e pacote de que o servidor precisa não sai.
- App com página própria sobe só em 127.0.0.1, com o comando escrito aqui (ADR-0007).
- O Termux não isola um app do outro: o que for instalado enxerga o mesmo que o ryx.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from ryx import outside
from ryx.modules import UserError
from ryx.outside import NPM, PYPI, Outside
from ryx.paths import Paths
from ryx.platform import run_status
from ryx.state import save_state
from ryx.text import printable

PACKAGE_RE = re.compile(r"[a-z0-9][a-z0-9+.-]{0,63}")
QUERY_RE = re.compile(r"[\w][\w +.-]{0,59}")
LINE_RE = re.compile(r"(Inst|Remv) (\S+)(?: \[([^\]]*)\])?(?: \((\S+))?")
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
    """Como o app fica no ar. `{home}`, `{data}` e `{prefix}` viram pastas deste aparelho.

    `{port}` vira a porta em que ele ficou aqui: a da vitrine, ou outra se ela estava ocupada.
    """

    port: int
    argv: tuple[str, ...]
    health: str = "/"
    note: str = ""
    page: bool = True  # False: banco ou fila, que outro programa usa pela porta
    folders: tuple[str, ...] = ()
    files: tuple[tuple[str, str], ...] = ()  # escritos só na primeira vez; `{secret}` é sorteado
    setup: tuple[str, ...] = ()  # roda uma vez, antes de abrir
    made: str = ""  # o que `setup` deixa pronto; se já existe, ele não roda
    wait: int = 20  # segundos até abrir; programa grande demora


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
    outside: Outside | None = None  # de fora do Termux; aí `package` é o próprio id
    ram: int = 0  # MB em uso, medidos num celular; 0 se não medi
    service: str = ""  # nome do serviço; outro que o id se o pacote já traz um com esse nome

    def __post_init__(self) -> None:
        object.__setattr__(self, "package", self.package or self.id)
        object.__setattr__(self, "service", self.service or self.id)


AI, WEB, FILES = "Inteligência artificial", "Servidores e páginas", "Arquivos e mídia"
BOTS = "Bots e automação"
CODE, DATA, NET = "Programar", "Bancos de dados", "Rede"
SHELL, FUN = "Terminal melhor", "Jogos e diversão"

DAY = "2026-12-31"  # quando os programas de fora do Termux foram abertos num celular
SECRET = "senha.txt"  # noqa: S105 — nome do arquivo, dentro da pasta do app


# Config do Gitea e do Forgejo. O primeiro que se cadastra vira o administrador.
FORGE = """RUN_MODE = prod
WORK_PATH = {data}

[server]
PROTOCOL = http
HTTP_ADDR = 127.0.0.1
HTTP_PORT = {port}
ROOT_URL = http://localhost:{port}/
DISABLE_SSH = true
OFFLINE_MODE = true

[database]
DB_TYPE = sqlite3
PATH = {data}/banco.db

[security]
INSTALL_LOCK = true
SECRET_KEY = {secret}
"""


def _drive() -> str:
    """Config do SFTPGo: só a página, com o SFTP dele desligado."""
    share = "{prefix}/share/sftpgo"
    return json.dumps(
        {
            "sftpd": {"bindings": [{"port": 0}]},
            "data_provider": {
                "driver": "sqlite",
                "name": "{data}/banco.db",
                "users_base_dir": "{data}/arquivos",
            },
            "smtp": {"templates_path": f"{share}/templates"},
            "httpd": {
                "templates_path": f"{share}/templates",
                "static_files_path": f"{share}/static",
                "openapi_path": f"{share}/openapi",
                "bindings": [{"port": "{port}", "address": "127.0.0.1"}],
            },
        },
        indent=2,
    ).replace('"{port}"', "{port}")


NODE_RED = """// Escrito pela loja do ryx na primeira vez; pode mudar à vontade.
const fs = require("fs"), crypto = require("crypto");
const hash = (text) => crypto.createHash("sha256").update(String(text)).digest();
const password = () => fs.readFileSync(__dirname + "/senha.txt", "utf8").trim();
const admin = { username: "admin", permissions: "*" };
const enter = (name, typed) =>
  name === "admin" && crypto.timingSafeEqual(hash(typed), hash(password())) ? admin : null;

module.exports = {
  uiHost: "127.0.0.1",
  uiPort: {port},
  credentialSecret: "{secret}",
  adminAuth: {
    type: "credentials",
    users: (name) => Promise.resolve(name === "admin" ? admin : null),
    authenticate: (name, typed) => Promise.resolve(enter(name, typed)),
  },
  telemetry: { enabled: false, updateNotification: false },
};
"""
RADICALE = """# Escrito pela loja do ryx na primeira vez; pode mudar à vontade.
[server]
hosts = 127.0.0.1:{port}

[auth]
type = htpasswd
htpasswd_filename = {data}/usuarios
htpasswd_encryption = plain

[storage]
filesystem_folder = {data}/agenda
"""

FORGE_NOTE = "O primeiro cadastro vira o administrador: faça o seu assim que abrir."
OPEN_NOTE = "Sem senha: qualquer app deste celular alcança. Não ponha na internet."

APPS = (
    App("ollama", "Ollama", AI, "Baixa e roda modelos de IA no próprio celular.", 62,
        start="ollama run qwen3:0.6b", web=Web(11434, ("env", "OLLAMA_HOST=127.0.0.1:{port}",
        "ollama", "serve"), note="Modelo grande esquenta o celular e gasta memória.")),
    App("llama-cpp", "llama.cpp", AI, "Motor leve para modelos GGUF, com o llama-server.", 30,
        start="llama-server --help"),
    App("codex", "Codex CLI", AI, "Agente de programação da OpenAI. Usa a sua conta.", 361,
        start="codex"),
    App("opencode", "OpenCode", AI, "Agente de programação aberto, com a IA que você quiser.", 109,
        start="opencode"),
    App("aichat", "AIChat", AI, "Conversa no terminal com muitos provedores de IA.", 11,
        start="aichat"),
    App("qwen", "Qwen Code", AI, "Agente de programação do Qwen, que lê e muda o seu projeto.", 142,
        start="qwen", outside=Outside(NPM, "@qwen-code/qwen-code", "0.35.1", DAY, "cli-entry.js",
        "qwen")),
    App("gemini-cli", "Gemini CLI", AI, "Agente de programação do Google. Usa a sua conta.", 123,
        start="gemini", outside=Outside(NPM, "@google/gemini-cli", "0.74.1", DAY,
        "bundle/gemini.js", "gemini")),
    App("openclaw", "OpenClaw", BOTS, "Assistente ligado 24 horas, que atende no Telegram, no "
        "WhatsApp e em outros.", 575, start="openclaw onboard", ram=530,
        outside=Outside(NPM, "openclaw", "2026.12.25", DAY, "openclaw.mjs", "openclaw",
        env=("OPENCLAW_STATE_DIR={data}", "OPENCLAW_CONFIG_PATH={data}/openclaw.json")),
        web=Web(18789, ("{open}", "gateway", "run", "--allow-unconfigured", "--bind", "loopback",
        "--port", "{port}", "--auth", "password", "--password-file", "{data}/senha.txt"),
        "/healthz",
        "Entre com a senha de ryx-apps/openclaw/senha.txt. Ele alcança o mesmo que o Termux.",
        files=((SECRET, "{secret}"),), wait=180)),
    App("node-red", "Node-RED", BOTS, "Liga serviços, sensores e avisos desenhando, sem "
        "programar.", 131, ram=119, outside=Outside(NPM, "node-red", "5.0.12", DAY, "red.js"),
        web=Web(1880, ("{open}", "--userDir", "{data}"), "/",
        "Entre com admin e a senha que está em ryx-apps/node-red/senha.txt.",
        files=((SECRET, "{secret}"), ("settings.js", NODE_RED)), wait=60)),
    App("dufs", "Dufs", WEB, "Manda e baixa arquivos do celular pelo navegador.", 4,
        web=Web(5001, ("dufs", "--bind", "127.0.0.1", "--port", "{port}", "--allow-upload",
        "--allow-search", "{data}"), note="Mostra só a pasta do app, em ryx-apps/dufs.")),
    App("syncthing", "Syncthing", WEB, "Sincroniza pastas entre seus aparelhos, sem nuvem.", 34,
        web=Web(8384, ("syncthing", "serve", "--no-browser", "--gui-address=127.0.0.1:{port}"),
        "/rest/noauth/health", "Fala com os seus outros aparelhos pela rede.")),
    App("pocketbase", "PocketBase", WEB, "Banco, login e API prontos para o seu app.", 33,
        web=Web(8090, ("pocketbase", "serve", "--http=127.0.0.1:{port}", "--dir={data}/pb"),
        "/api/health")),
    App("caddy", "Caddy", WEB, "Servidor de sites moderno.", 57,
        web=Web(8085, ("caddy", "file-server", "--root", "{data}", "--listen", "127.0.0.1:{port}",
        "--browse"), note="Publica a pasta ryx-apps/caddy.")),
    App("darkhttpd", "darkhttpd", WEB, "O menor servidor de páginas que existe.", 1,
        web=Web(8086, ("darkhttpd", "{data}", "--port", "{port}", "--addr", "127.0.0.1"))),
    App("nginx", "nginx", WEB, "Servidor web e porta de entrada para outros.", 2),
    App("gitea", "Gitea", WEB, "Seu próprio GitHub, no celular.", 128,
        web=Web(3001, ("gitea", "web", "--config", "{data}/app.ini"), "/api/healthz", FORGE_NOTE,
        files=(("app.ini", FORGE),))),
    App("forgejo", "Forgejo", WEB, "Seu próprio GitHub, mantido pela comunidade.", 123,
        web=Web(3002, ("forgejo", "web", "--config", "{data}/app.ini"), "/api/healthz", FORGE_NOTE,
        files=(("app.ini", FORGE),))),
    App("gotify", "Gotify", WEB, "Central de avisos: seus programas mandam, você recebe.", 66,
        web=Web(8091, ("env", "GOTIFY_SERVER_LISTENADDR=127.0.0.1", "GOTIFY_SERVER_PORT={port}",
        "GOTIFY_DEFAULTUSER_PASS_FILE={data}/senha.txt", "gotify"), "/health",
        "Entre com admin e a senha que está em ryx-apps/gotify/senha.txt.", folders=("data",),
        files=((SECRET, "{secret}"),))),
    App("mailpit", "Mailpit", WEB, "Caixa de e-mail de mentira, para testar os seus programas.", 26,
        web=Web(8025, ("mailpit", "--listen", "127.0.0.1:{port}", "--smtp", "127.0.0.1:1025",
        "--database", "{data}/mailpit.db", "--disable-version-check"), "/livez", OPEN_NOTE)),
    App("grafana", "Grafana", WEB, "Gráficos e painéis de qualquer medida.", 734,
        web=Web(3003, ("grafana", "server", "--homepath", "{prefix}/share/grafana",
        "cfg:server.http_addr=127.0.0.1", "cfg:server.http_port={port}",
        "cfg:paths.data={data}/dados",
        "cfg:paths.logs={data}/registros", "cfg:paths.plugins={data}/extras",
        "cfg:analytics.reporting_enabled=false", "cfg:analytics.check_for_updates=false"),
        "/api/health", "Entre com admin e admin; ele pede uma senha nova na hora.")),
    App("sftpgo", "SFTPGo", WEB, "O seu Google Drive: arquivos por pessoa, com senha.", 85,
        web=Web(8092, ("sftpgo", "serve", "-c", "{data}", "--log-file-path="), "/healthz",
        "Ao abrir, crie o administrador; depois, em Users, crie quem vai guardar arquivos.",
        folders=("arquivos",), files=(("sftpgo.json", _drive()),))),
    App("shiori", "Shiori", WEB, "Guarda links e páginas para ler depois.", 41,
        web=Web(8093, ("shiori", "--storage-directory", "{data}", "server", "--address",
        "127.0.0.1", "--port", "{port}"), note="Entre com shiori e a senha gopher, e troque a "
        "senha em Settings.")),
    App("lighttpd", "lighttpd", WEB, "Servidor de páginas leve.", 1),
    App("haproxy", "HAProxy", WEB, "Divide as visitas entre vários servidores.", 6),
    App("goaccess", "GoAccess", WEB, "Lê o registro do seu site e mostra as visitas.", 2,
        start="goaccess --help"),
    App("zola", "Zola", WEB, "Gera sites rápidos a partir de texto.", 43, start="zola --help"),
    App("mdbook", "mdBook", WEB, "Transforma textos num livro com página.", 11,
        start="mdbook --help"),
    App("miniflux", "Miniflux", WEB, "Leitor de notícias. Precisa do PostgreSQL.", 24),
    App("hugo", "Hugo", WEB, "Gera sites completos a partir de texto.", 63, start="hugo help"),
    App("radicale", "Radicale", WEB, "Agenda e contatos seus, para usar em qualquer aparelho.", 13,
        ram=33, outside=Outside(PYPI, "radicale", "3.9.4", DAY, "radicale"),
        web=Web(5232, ("{open}", "--config", "{data}/config.ini"), "/.web/",
        "Entre com admin e a senha que está em ryx-apps/radicale/senha.txt.",
        files=((SECRET, "{secret}"), ("usuarios", "admin:{password}\n"),
        ("config.ini", RADICALE)))),
    App("tiddlywiki", "TiddlyWiki", WEB, "Caderno de notas, tarefas e diário que vira site.", 67,
        ram=106, outside=Outside(NPM, "tiddlywiki", "5.4.1", DAY, "tiddlywiki.js"),
        web=Web(8094, ("{open}", "{data}/caderno", "--listen", "host=127.0.0.1", "port={port}",
        "credentials=../usuarios.csv", "readers=(authenticated)", "writers=(authenticated)"), "/",
        "Entre com admin e a senha que está em ryx-apps/tiddlywiki/senha.txt.",
        files=((SECRET, "{secret}"), ("usuarios.csv", "username,password\nadmin,{password}\n")),
        setup=("{open}", "{data}/caderno", "--init", "server"), made="caderno")),
    App("navidrome", "Navidrome", FILES, "O seu Spotify, com as suas músicas.", 70,
        web=Web(4533, ("navidrome", "--address", "127.0.0.1", "--port", "{port}", "--musicfolder",
        "{data}/musicas", "--datafolder", "{data}/dados"), "/ping",
        "Ponha as músicas em ryx-apps/navidrome/musicas.", folders=("musicas", "dados"))),
    App("jellyfin-server", "Jellyfin", FILES, "O seu Netflix, com os seus vídeos.", 110),
    App("ffmpeg", "FFmpeg", FILES, "Converte e corta qualquer vídeo ou áudio.", 38,
        start="ffmpeg -help"),
    App("mpv", "mpv", FILES, "Toca áudio e vídeo pelo terminal.", 5, start="mpv --help"),
    App("rclone", "rclone", FILES, "Liga o celular a Google Drive, S3 e outros.", 86,
        start="rclone config"),
    App("restic", "restic", FILES, "Backup criptografado e rápido.", 51, start="restic help"),
    App("yt-dlp", "yt-dlp", FILES, "Baixa vídeo e áudio de páginas da internet.", 11,
        "python-yt-dlp", "yt-dlp --help"),
    App("gallery-dl", "gallery-dl", FILES, "Baixa álbuns e galerias inteiras da internet.", 9,
        start="gallery-dl --help",
        outside=Outside(PYPI, "gallery-dl", "1.32.23", DAY, "gallery_dl", "gallery-dl")),
    App("kiwix", "Kiwix", FILES, "Lê a Wikipédia inteira sem internet.", 1, "kiwix-tools",
        "kiwix-serve --help"),
    App("espeak", "eSpeak", FILES, "Lê texto em voz alta.", 25, start="espeak --help"),
    App("aria2", "aria2", FILES, "Baixador com várias conexões e torrent.", 3,
        start="aria2c --help"),
    App("transmission", "Transmission", FILES, "Baixa torrent e mostra tudo numa página.", 13,
        service="transmission-ryx",
        web=Web(9091, ("transmission-daemon", "--foreground", "--config-dir", "{data}/config",
        "--download-dir", "{data}/baixados", "--port", "{port}", "--rpc-bind-address", "127.0.0.1",
        "--allowed", "127.0.0.1"), "/transmission/web/",
        "Os arquivos ficam em ryx-apps/transmission/baixados. Troca dados com outras pessoas.",
        folders=("config", "baixados"))),
    App("borgbackup", "Borg", FILES, "Backup que só guarda o que mudou.", 2, start="borg --help"),
    App("rsync", "rsync", FILES, "Copia pastas entre aparelhos, só o que mudou.", 1,
        start="rsync --help"),
    App("pandoc", "Pandoc", FILES, "Converte documento de um formato para outro.", 272,
        start="pandoc --help"),
    App("imagemagick", "ImageMagick", FILES, "Converte e edita imagens em lote.", 18,
        start="magick -help"),
    App("tesseract", "Tesseract", FILES, "Lê o texto que está dentro de uma foto.", 28,
        start="tesseract --help"),
    App("mc", "Midnight Commander", FILES, "Dois painéis para mover e copiar arquivos.", 3,
        start="mc"),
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
    App("nodejs-lts", "Node.js", CODE, "JavaScript no servidor, versão estável.", 46,
        start="node --version"),
    App("bun", "Bun", CODE, "JavaScript rápido, com tudo incluído.", 131, start="bun --help"),
    App("deno", "Deno", CODE, "JavaScript e TypeScript com permissões.", 96, start="deno --help"),
    App("openjdk-21", "Java 21", CODE, "Java, para programas e servidores de jogo.", 243,
        start="java --version"),
    App("helix", "Helix", CODE, "Editor moderno, pronto para usar.", 35, start="hx"),
    App("gitui", "GitUI", CODE, "Git em tela cheia, muito leve.", 7, start="gitui"),
    App("just", "just", CODE, "Guarda os comandos do seu projeto.", 5, start="just --help"),
    App("uv", "uv", CODE, "Projetos e pacotes Python em segundos.", 34, start="uv --help"),
    App("kubectl", "kubectl", CODE, "Comanda servidores Kubernetes.", 58, start="kubectl --help"),
    App("k9s", "K9s", CODE, "Kubernetes em tela cheia.", 138, start="k9s"),
    App("opentofu", "OpenTofu", CODE, "Cria servidores a partir de um arquivo.", 110,
        start="tofu --help"),
    App("qemu", "QEMU", CODE, "Máquina virtual de PC, sem tela. É lenta no celular.", 25,
        "qemu-system-x86-64-headless", "qemu-system-x86_64 --help"),
    App("proot-distro", "Linux completo", CODE, "Instala Debian ou Ubuntu dentro do Termux.", 2,
        start="proot-distro list"),
    App("postgresql", "PostgreSQL", DATA, "Banco de dados completo.", 30,
        web=Web(5432, ("postgres", "-D", "{data}/banco", "-h", "127.0.0.1", "-p", "{port}", "-k",
        "{data}"), note="Usuário ryx, senha em ryx-apps/postgresql/senha.txt.", page=False,
        files=((SECRET, "{secret}"),),
        setup=("initdb", "-D", "{data}/banco", "--username=ryx", "--auth-local=trust",
        "--auth-host=scram-sha-256", "--pwfile={data}/senha.txt", "--encoding=UTF8", "--locale=C"),
        made="banco/PG_VERSION")),
    App("mariadb", "MariaDB", DATA, "Banco compatível com o MySQL.", 193,
        web=Web(3306, ("mariadbd", "--datadir={data}/banco", "--bind-address=127.0.0.1",
        "--port={port}", "--socket={data}/mariadb.sock"), page=False,
        note="Para entrar: mariadb --socket ~/ryx-apps/mariadb/mariadb.sock",
        setup=("mariadb-install-db", "--datadir={data}/banco", "--skip-test-db"),
        made="banco/mysql")),
    App("sqlite", "SQLite", DATA, "Banco num arquivo só.", 2, start="sqlite3 --help"),
    App("duckdb", "DuckDB", DATA, "Consulta planilha e arquivo grande como banco.", 51,
        start="duckdb --help"),
    App("usql", "usql", DATA, "Um terminal só para todo tipo de banco.", 66, start="usql --help"),
    App("redis", "Redis", DATA, "Memória rápida para filas e cache.", 4,
        web=Web(6380, ("redis-server", "--bind", "127.0.0.1", "--port", "{port}", "--dir", "{data}",
        "--appendonly", "yes"), note=OPEN_NOTE, page=False)),
    App("valkey", "Valkey", DATA, "Continuação livre do Redis.", 5,
        web=Web(6379, ("valkey-server", "--bind", "127.0.0.1", "--port", "{port}", "--dir",
        "{data}", "--appendonly", "yes"), note=OPEN_NOTE, page=False)),
    App("memcached", "Memcached", DATA, "Cache simples na memória.", 1,
        web=Web(11211, ("memcached", "-l", "127.0.0.1", "-p", "{port}", "-U", "0"), note=OPEN_NOTE,
        page=False)),
    App("mosquitto", "Mosquitto", NET, "Central de mensagens para casa inteligente.", 1,
        service="mosquitto-ryx", web=Web(1883, ("mosquitto", "-p", "{port}"), page=False,
        note="Assim só atende este celular. Para a casa toda, precisa de config com senha.")),
    App("frp", "frp", NET, "Leva um servidor seu para fora, pela sua própria máquina.", 38,
        start="frpc --help"),
    App("cloudflared", "cloudflared", NET, "Túnel da Cloudflare. Põe na internet o que você abrir.",
        28, start="cloudflared tunnel --help"),
    App("wireguard-tools", "WireGuard", NET, "Ferramentas de VPN. O túnel usa o app do Android.", 1,
        start="wg help"),
    App("tor", "Tor", NET, "Rede anônima para os seus programas.", 29,
        service="tor-ryx",
        web=Web(9050, ("tor", "--SocksPort", "127.0.0.1:{port}", "--DataDirectory", "{data}/tor"),
        note="Aponte o programa para o SOCKS em 127.0.0.1:{port}.", page=False)),
    App("speedtest-go", "Teste de velocidade", NET, "Mede a sua internet no terminal.", 9,
        start="speedtest-go"),
    App("gping", "gping", NET, "Ping com gráfico.", 2, start="gping 1.1.1.1"),
    App("httpie", "HTTPie", NET, "Testa API com comandos simples.", 1, start="http --help"),
    App("websocat", "websocat", NET, "Conversa com WebSocket pelo terminal.", 3,
        start="websocat --help"),
    App("nmap", "Nmap", NET, "Mostra o que está ligado na sua rede.", 27, start="nmap --help"),
    App("mosh", "Mosh", NET, "SSH que aguenta sinal ruim.", 1, start="mosh --help"),
    App("tmux", "tmux", SHELL, "Várias janelas que continuam abertas.", 1, start="tmux"),
    App("zellij", "Zellij", SHELL, "Janelas com atalhos na tela.", 52, start="zellij"),
    App("htop", "htop", SHELL, "O que está rodando, ao vivo.", 1, start="htop"),
    App("ripgrep", "ripgrep", SHELL, "Acha texto em milhares de arquivos na hora.", 4,
        start="rg --help"),
    App("fd", "fd", SHELL, "Acha arquivo pelo nome, rápido.", 3, start="fd --help"),
    App("eza", "eza", SHELL, "Lista de arquivos com cores e ícones.", 2, start="eza"),
    App("duf", "duf", SHELL, "Espaço livre em tabela.", 4, start="duf"),
    App("jq", "jq", SHELL, "Lê e transforma JSON.", 1, start="jq --help"),
    App("atuin", "Atuin", SHELL, "Histórico do terminal com busca.", 68, start="atuin --help"),
    App("nushell", "Nushell", SHELL, "Terminal que entende tabelas.", 67, start="nu"),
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


@dataclass(frozen=True)
class Kit:
    """Vários apps de uma vez, para um objetivo."""

    id: str
    name: str
    about: str
    apps: tuple[str, ...]

    @property
    def served(self) -> tuple[App, ...]:
        """Os que ficam no ar; o resto do conjunto é de terminal."""
        return tuple(CATALOGUE[name] for name in self.apps if CATALOGUE[name].web)


KITS = {
    kit.id: kit
    for kit in (
        Kit("ia", "IA no celular", "Modelos rodando aqui dentro e conversa no terminal.",
            ("ollama", "aichat")),
        Kit("bots", "Bots 24 horas", "Um assistente e as suas automações, sempre no ar.",
            ("openclaw", "node-red")),
        Kit("site", "Site no ar", "Páginas, banco com login e a saída para a internet.",
            ("caddy", "pocketbase", "cloudflared")),
        Kit("nuvem", "A sua nuvem", "Arquivos com usuário e senha, pastas em sincronia e links.",
            ("sftpgo", "syncthing", "shiori")),
        Kit("equipe", "Código em casa", "O seu GitHub, com avisos no celular e teste de e-mail.",
            ("forgejo", "gotify", "mailpit")),
        Kit("programar", "Programar", "Editor, Git em tela cheia, GitHub e JavaScript.",
            ("neovim", "lazygit", "gh", "nodejs-lts", "ripgrep", "fd")),
        Kit("midia", "Música e vídeo", "O seu Spotify, conversor e downloads.",
            ("navidrome", "ffmpeg", "transmission")),
        Kit("pessoal", "Agenda e notas", "Compromissos, contatos e caderno, sem nuvem.",
            ("radicale", "tiddlywiki")),
        Kit("casa", "Casa e avisos", "Mensagens da casa, avisos e pastas sincronizadas.",
            ("mosquitto", "gotify", "syncthing")),
        Kit("dados", "Bancos de dados", "Banco completo, cache e consultas.",
            ("postgresql", "valkey", "sqlite", "duckdb")),
        Kit("terminal", "Terminal turbinado", "Janelas, busca, cores e linha de comando bonita.",
            ("tmux", "fish", "starship", "fzf", "bat", "zoxide", "eza", "htop")),
    )
}  # fmt: skip


def by_package(package: str) -> App | None:
    return next((app for app in APPS if app.package == package), None)


def by_service(name: str) -> App | None:
    return next((app for app in APPS if app.web and app.service == name), None)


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
    versions: tuple[tuple[str, str, str], ...] = ()  # (pacote, de, para) do que atualiza

    def lines(self) -> list[str]:
        parts = (("entra", self.adds), ("atualiza", self.updates), ("sai", self.drops))
        return [
            f"  {word}: {', '.join(names[:MAX_SAID])}"
            + (f" e mais {len(names) - MAX_SAID}" if len(names) > MAX_SAID else "")
            for word, names in parts
            if names
        ]


def read_change(out: str) -> Change:
    adds, updates, drops, versions = [], [], [], []
    for line in out.splitlines():
        match = LINE_RE.match(line)
        if match:
            kind, name, old, new = match.groups()
            (drops if kind == "Remv" else updates if old is not None else adds).append(name)
            if kind == "Inst" and old is not None:
                versions.append((name, old, new or ""))
    return Change(tuple(adds), tuple(updates), tuple(drops), tuple(versions))


INFO = {"Version": "version", "Homepage": "site", "Depends": "depends", "Maintainer": "keeper",
        "Description": "about", "Installed-Size": "size", "Size": "download"}  # fmt: skip


def read_info(out: str) -> dict[str, object]:
    """A primeira ficha do `apt-cache show`: a versão que seria instalada."""
    found: dict[str, object] = {}
    for line in out.partition("\n\n")[0].splitlines():
        key, colon, value = line.partition(":")
        if colon and key in INFO:
            found[INFO[key]] = printable(value.strip(), 400)
    size, download = str(found.get("size", "")), str(found.get("download", ""))
    depends = [part.split()[0] for part in str(found.get("depends", "")).split(",") if part.strip()]
    site = str(found.get("site", ""))
    return {
        "version": found.get("version"),
        "about": found.get("about"),
        "keeper": found.get("keeper"),
        "site": site if site.startswith(("https://", "http://")) else None,
        "mb": max(1, int(size) // 1024) if size.isdecimal() else None,
        "download_mb": max(1, int(download) // 1024**2) if download.isdecimal() else None,
        "depends": depends[:40],
    }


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

    def info(self, package: str) -> dict[str, object]:
        """A ficha do pacote na lista que o aparelho já baixou."""
        if self._which("apt-cache") is None:
            raise UserError("a loja só funciona no Termux, com o pkg")
        code, out = self._read("apt-cache", "show", "--", package)
        if code != 0 or not out:
            raise UserError(f"{package} não está no repositório do Termux")
        return read_info(out)

    def weigh(self, found: Change) -> tuple[int, int] | None:
        """(baixa, ocupa) em bytes, com as dependências. None se o apt não souber dizer."""
        names = [*found.adds, *found.updates]
        if not names or self._which("apt-cache") is None:
            return None
        code, out = self._read("apt-cache", "show", "--no-all-versions", "--", *names)
        if code != 0:
            return None
        download = grows = 0
        seen = set()
        for sheet in out.split("\n\n"):
            rows = dict(line.split(": ", 1) for line in sheet.splitlines() if ": " in line)
            name, size = rows.get("Package", ""), rows.get("Size", "")
            if name not in names or name in seen or not size.isdecimal():
                continue
            seen.add(name)
            download += int(size)
            kept = rows.get("Installed-Size", "")
            if name in found.adds and kept.isdecimal():
                grows += int(kept) * 1024
        return (download, grows) if len(seen) == len(set(names)) else None

    def updates(self) -> Change:
        """O que uma atualização faria, com a lista que o aparelho já baixou."""
        self.require()
        code, out = self._read("apt-get", "-s", "-q", "dist-upgrade")
        if code != 0:
            raise UserError("o apt não conseguiu montar a atualização; confira com: pkg update")
        found = read_change(out)
        self._keep(found)
        return found

    @staticmethod
    def _keep(found: Change) -> None:
        locked = sorted(PROTECTED & set(found.drops))
        if locked:
            raise UserError(f"não tiro {', '.join(locked)}: o servidor depende disso")

    def change(self, verb: str, *packages: str) -> Change:
        """Pergunta ao apt, sem baixar nem gravar nada."""
        self.require()
        package = ", ".join(packages)
        code, out = self._read("apt-get", "-s", "-q", verb, *packages)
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
        self._keep(found)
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


# ---- a porta de cada app neste aparelho ---------------------------------------------------------

SPARE = range(8700, 8800)  # quando a da vitrine já é de outro programa


def ports(paths: Paths) -> dict[str, int]:
    try:
        data = json.loads((paths.state_dir / "loja.json").read_text(encoding="utf-8"))
        saved = data["ports"].items()
    except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError):
        return {}
    return {key: port for key, port in saved if key in CATALOGUE and port in SPARE}


def keep_port(paths: Paths, app: App) -> None:
    saved = ports(paths)
    if app.web and app.web.port in SPARE and saved.get(app.id) != app.web.port:
        found = {**saved, app.id: app.web.port}
        save_state(paths.state_dir / "loja.json", {"version": 1, "ports": found})


def on_port(app: App, port: int) -> App:
    if app.web is None:
        return app
    note = app.web.note.replace("{port}", str(port))
    return replace(app, web=replace(app.web, port=port, note=note))


def here(app: App, chosen: Mapping[str, int]) -> App:
    """O app na porta em que ele ficou neste aparelho."""
    return on_port(app, chosen.get(app.id, app.web.port)) if app.web else app


def tied(app: App, home: Path) -> bool:
    """A config já escrita traz a porta? Aí ela não pode mais mudar sozinha."""
    files = app.web.files if app.web else ()
    return any("{port}" in text and (data_dir(app, home) / name).exists() for name, text in files)


def prefix() -> str:
    return os.environ.get("PREFIX", "/data/data/com.termux/files/usr")


def _fill(app: App, home: Path, parts: tuple[str, ...], programs: Path | None) -> list[str]:
    places = {
        "data": str(data_dir(app, home)),
        "home": str(home),
        "prefix": prefix(),
        "port": str(app.web.port) if app.web else "",
    }
    filled: list[str] = []
    for part in parts:
        if part == "{open}" and app.outside:
            place = (programs or home / ".local/share/ryx/programas") / app.id
            filled += outside.opener(app.outside, place, prefix(), data_dir(app, home))
        else:
            filled.append(part.format_map(places) if "{" in part else part)
    return filled


def command(app: App, home: Path, programs: Path | None = None) -> list[str]:
    if app.web is None:
        raise UserError(f"{app.name} não tem página própria; abra pelo terminal")
    return _fill(app, home, app.web.argv, programs)


def prepare(app: App, home: Path, programs: Path | None = None) -> list[str] | None:
    """Cria a pasta e os arquivos da primeira vez, sem tocar nos que já existem.

    Devolve o comando que ainda falta rodar antes de abrir, se houver.
    """
    if app.web is None:
        return None
    folder = data_dir(app, home)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in app.web.folders:
        (folder / name).mkdir(exist_ok=True, mode=0o700)
    for name, text in app.web.files:
        body = text.replace("{data}", str(folder)).replace("{secret}", secrets.token_urlsafe(18))
        body = body.replace("{prefix}", prefix()).replace("{port}", str(app.web.port))
        if "{password}" in body:  # a mesma senha que a pessoa vê em senha.txt
            body = body.replace("{password}", (folder / SECRET).read_text(encoding="utf-8").strip())
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        try:
            fd = os.open(folder / name, flags, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(body)
    if app.web.setup and not (folder / app.web.made).exists():
        return _fill(app, home, app.web.setup, programs)
    return None


def manifest(app: App) -> dict[str, object]:
    """O app no formato do ADR-0007, para o validador conferir."""
    if app.web is None:
        raise UserError(f"{app.name} não tem página própria")
    folder = f"ryx-apps/{app.id}"
    return {
        "id": app.id,
        "name": app.name,
        "version": app.outside.version if app.outside else "repositório do Termux",
        "kind": app.outside.registry if app.outside else "termux-pkg",
        "package": app.outside.name if app.outside else app.package,
        "bind": "127.0.0.1",
        "port": app.web.port,
        "data_dir": folder,
        "service": {"name": app.service, "run": command(app, Path("/home"))},
        "route": {"path_prefix": f"/{app.id}"},
        "health": {"path": app.web.health, "expect_status": 200, "timeout_s": 10},
        "uninstall": {"remove_dirs": []},
        "personal_data": False,
    }


def programs(paths: Paths) -> dict[str, str | None]:
    """Os de fora do Termux que estão instalados, e por que instalar de novo, se for o caso."""
    return {
        app.id: outside.stale(paths, app.id, app.outside)
        for app in APPS
        if app.outside and outside.version(paths, app.id)
    }


def kits(
    installed: set[str] | None, services: Mapping[str, str] | None = None
) -> list[dict[str, object]]:
    """Os conjuntos e quanto deles já está instalado e no ar. Sem medida, None."""
    return [
        {
            "id": kit.id,
            "name": kit.name,
            "about": kit.about,
            "apps": [CATALOGUE[name].name for name in kit.apps],
            "mb": sum(CATALOGUE[name].mb for name in kit.apps),
            "missing": None
            if installed is None
            else sum(CATALOGUE[name].package not in installed for name in kit.apps),
            "serves": len(kit.served),
            "up": None
            if services is None
            else sum(services.get(app.service) == "RUNNING" for app in kit.served),
        }
        for kit in KITS.values()
    ]


def overview(
    installed: set[str] | None,
    services: Mapping[str, str],
    late: Mapping[str, str | None] | None = None,
    chosen: Mapping[str, int] | None = None,
) -> list[dict[str, object]]:
    """A vitrine com o estado de cada app. `installed` None vira desconhecido, nunca "não".

    `installed` traz os pacotes do Termux e os ids dos programas de fora; `late`, os atrasados.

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
            "url": f"http://localhost:{app.web.port}" if app.web and app.web.page else None,
            "address": f"127.0.0.1:{app.web.port}" if app.web else None,
            "serves": app.web is not None,
            "package": app.package,
            "note": app.web.note if app.web else "",
            "service": services.get(app.service),
            "unit": app.service,
            "from": app.outside.place if app.outside else "Termux",
            "ram": app.ram or None,
            "update": (late or {}).get(app.id),
        }
        for app in (here(item, chosen or {}) for item in APPS)
    ]
