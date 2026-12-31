"""A vitrine da loja: cada app, como ele fica no ar e os conjuntos prontos. Só dados, nada grava.

Para pôr um app aqui: instale e abra num celular, meça, e escreva só o que viu (ADR-0017 e 0031).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from ryx.shop.outside import NPM, PYPI, Outside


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
