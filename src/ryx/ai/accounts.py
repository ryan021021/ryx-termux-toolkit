"""Contas de IA: cada pessoa liga as próprias, por login direto ou com a chave dela (ADR-0020).

- Login direto só pelo caminho que o provedor oferece a programas de terceiros, por OAuth com PKCE:
  a pessoa entra no site deles, autoriza, e a chave nasce lá.
- Claude Code, Codex e outros programas têm login próprio. O ryx abre o login deles e pergunta se
  deu certo; nunca lê, copia nem guarda a credencial.
- A chave fica na pasta de estado, com permissão 0600, fora do backup, e nenhum erro a cita.
- Só HTTPS, ou o próprio aparelho por IP: a chave não anda sem criptografia.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from ryx.core import capabilities
from ryx.core.locks import LockBusy, exclusive
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.state import save_state

VERSION = 1
PREFIX = "conta:"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,23}")
KEY_RE = re.compile(r"[\x21-\x7e]{8,4096}")
MODEL_RE = re.compile(r"[A-Za-z0-9@~][A-Za-z0-9._:/@+~-]{0,159}")
CODE_RE = re.compile(r"[A-Za-z0-9._~+/=-]{8,512}")
CLIENT_RE = re.compile(r"[A-Za-z0-9._~:/-]{8,200}")
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_PATH = r"(?:/[A-Za-z0-9._~-]{1,60}){0,6}"
REMOTE_RE = re.compile(rf"https://{_LABEL}(?:\.{_LABEL})+(?::([1-9][0-9]{{0,4}}))?{_PATH}")
LOCAL_RE = re.compile(rf"http://(?:127\.0\.0\.1|\[::1\]):([1-9][0-9]{{0,4}}){_PATH}")
MAX_ACCOUNTS = 20
DEFAULT_REPLY_TOKENS, MAX_REPLY_TOKENS = 1024, 32768
DEFAULT_DAILY, MAX_DAILY = 100, 5000
LOCK_WAIT_S = 5.0


@dataclass(frozen=True)
class Provider:
    """Um serviço que fala o protocolo da OpenAI. Endereços conferidos na documentação oficial."""

    id: str
    name: str
    about: str
    url: str
    keys: str  # página onde a pessoa cria a chave
    limit_field: str = "max_tokens"
    first: str = ""  # o modelo com que a conta nasce, se o serviço ainda o tiver

    @property
    def local(self) -> bool:
        return self.url.startswith("http://")

    @property
    def login(self) -> bool:
        """O serviço oferece login direto a programas de terceiros?"""
        return self.id in DOORS


@dataclass(frozen=True)
class Door:
    """Login que o próprio serviço oferece a programas de terceiros, sem segredo do programa."""

    authorize: str
    token: str
    ask: tuple[tuple[str, str], ...] = ()  # o mínimo que o ryx pede: conversar com modelo
    register: str = ""  # onde este aparelho se apresenta antes (RFC 7591)
    issuer: str = ""  # quem tem de assinar a volta
    budget: bool = False  # aceita teto de gasto no pedido
    shows_code: bool = False  # sem painel, o site mostra o código para colar


DOORS = {
    "openrouter": Door("https://openrouter.ai/auth", "", shows_code=True),
    "kilo": Door(
        "https://uts.kiloapps.io/authorize",
        "https://uts.kiloapps.io/token",
        (("scope", "kilo-gateway:inference"), ("resource", "https://ai-gateway.kilo.ai")),
        register="https://uts.kiloapps.io/register",
        issuer="https://uts.kiloapps.io",
    ),
    "pollinations": Door(
        "https://enter.pollinations.ai/authorize",
        "https://enter.pollinations.ai/api/oauth/token",
        (("models", "text"), ("expiry", "30")),
        budget=True,
    ),
}


PROVIDERS: dict[str, Provider] = {
    item.id: item
    for item in (
        Provider("openrouter", "OpenRouter", "Um login para centenas de modelos, alguns grátis.",
                 "https://openrouter.ai/api/v1", "https://openrouter.ai/keys"),
        Provider("kilo", "Kilo", "Um login para muitos modelos. Os grátis podem treinar com o que "
                 "você escreve.", "https://ai-gateway.kilo.ai/api/v1", "https://app.kilo.ai",
                 first="kilo-auto/free"),
        Provider("pollinations", "Pollinations", "Entra com o GitHub e usa o saldo de lá, com o "
                 "teto que você marcar.", "https://gen.pollinations.ai/v1",
                 "https://enter.pollinations.ai", first="openai/gpt-5.4-nano"),
        Provider("groq", "Groq", "Modelos abertos com resposta muito rápida. Tem plano grátis.",
                 "https://api.groq.com/openai/v1", "https://console.groq.com/keys",
                 limit_field="max_completion_tokens"),
        Provider("gemini", "Google Gemini", "Os modelos do Google, com a chave do AI Studio.",
                 "https://generativelanguage.googleapis.com/v1beta/openai",
                 "https://aistudio.google.com/apikey"),
        Provider("openai", "OpenAI", "Os modelos GPT. Cobra por uso.",
                 "https://api.openai.com/v1",
                 "https://platform.openai.com/settings/organization/api-keys",
                 limit_field="max_completion_tokens"),
        Provider("anthropic", "Anthropic", "Os modelos Claude pela API. Cobra por uso.",
                 "https://api.anthropic.com/v1", "https://platform.claude.com/keys/api-keys"),
        Provider("deepseek", "DeepSeek", "Modelos de raciocínio. Cobra por uso.",
                 "https://api.deepseek.com", "https://platform.deepseek.com/api_keys"),
        Provider("mistral", "Mistral", "Modelos europeus, bons em vários idiomas.",
                 "https://api.mistral.ai/v1", "https://console.mistral.ai"),
        Provider("cerebras", "Cerebras", "Modelos abertos em chip próprio, muito rápidos.",
                 "https://api.cerebras.ai/v1", "https://cloud.cerebras.ai"),
        Provider("huggingface", "Hugging Face", "Vários provedores atrás de um token só.",
                 "https://router.huggingface.co/v1", "https://huggingface.co/settings/tokens"),
        Provider("nvidia", "NVIDIA", "Modelos abertos hospedados pela NVIDIA.",
                 "https://integrate.api.nvidia.com/v1", "https://build.nvidia.com"),
        Provider("ollama", "Ollama", "Modelos neste aparelho, sem conta e sem internet.",
                 "http://127.0.0.1:11434/v1", ""),
        Provider("lmstudio", "LM Studio", "Modelos no seu computador, sem conta.",
                 "http://127.0.0.1:1234/v1", ""),
        Provider("outro", "Outro serviço", "Qualquer endereço que fale o protocolo da OpenAI.",
                 "", ""),
    )
}  # fmt: skip


@dataclass(frozen=True)
class Program:
    """Programa de IA com login próprio. O ryx só abre o login e pergunta como está."""

    command: str
    name: str
    login: tuple[str, ...]
    status: tuple[str, ...]  # vazio: o programa não tem como dizer
    device: bool  # o login mostra um endereço, então serve para o painel
    code: tuple[str, ...] = ()  # outro login, por código: para navegador em outro aparelho


PROGRAMS: dict[str, Program] = {
    item.command: item
    for item in (
        Program("claude", "Claude Code", ("auth", "login"), ("auth", "status"), False),
        # O login por código do Codex só funciona se a pessoa o ligar na segurança do ChatGPT.
        Program(
            "codex", "Codex CLI", ("login",), ("login", "status"), True, ("login", "--device-auth")
        ),
        Program("grok", "Grok Build", ("login", "--device-auth"), (), True),
        Program("copilot", "GitHub Copilot CLI", ("login", "--device-code"), (), True),
        Program("agy", "Antigravity CLI", ("login",), ("login", "--status"), False),
        Program("opencode", "OpenCode", ("auth", "login"), (), False),
        Program("gemini", "Gemini CLI", (), (), False),
    )
}


@dataclass(frozen=True)
class Account:
    name: str
    provider: str
    url: str
    key: str = field(repr=False)
    model: str
    max_tokens: int = DEFAULT_REPLY_TOKENS
    daily: int = DEFAULT_DAILY
    renew: str = field(default="", repr=False)  # troca a chave vencida por outra, uma vez
    client: str = ""  # como o serviço conhece este aparelho
    until: int = 0  # quando a chave vence; 0 se não vence

    @property
    def local(self) -> bool:
        return self.url.startswith("http://")

    @property
    def brain(self) -> str:
        return PREFIX + self.name


def normalize_url(raw: str) -> str:
    """HTTPS com nome, ou o próprio aparelho por IP; sem senha, pergunta nem trecho no endereço."""
    url = raw.strip().rstrip("/").removesuffix("/chat/completions")
    match = REMOTE_RE.fullmatch(url) or LOCAL_RE.fullmatch(url)
    parts = urlsplit(url).path.split("/") if match else []
    if match is None or int(match.group(1) or 443) > 65535 or ".." in parts or "." in parts:
        raise UserError(
            "endereço inválido: use https://NOME/v1, ou http://127.0.0.1:PORTA/v1 se o modelo roda "
            "neste aparelho. Para usar o modelo de outro computador seu, ligue os dois pelo mesh"
        )
    return url


def check(account: Account) -> Account:
    if not NAME_RE.fullmatch(account.name):
        raise UserError("nome da conta: use a-z, 0-9, - e _, até 24")
    if account.provider not in PROVIDERS:
        raise UserError(f"provedor desconhecido; use um de: {', '.join(PROVIDERS)}")
    if normalize_url(account.url) != account.url:
        raise UserError("endereço da conta fora do formato")
    if not account.local and not account.key:
        raise UserError("falta a chave dessa conta")
    if account.key and not KEY_RE.fullmatch(account.key):
        raise UserError("isso não parece uma chave: sem espaço nem acento")
    if not MODEL_RE.fullmatch(account.model):
        raise UserError("nome de modelo inválido")
    if not 1 <= account.max_tokens <= MAX_REPLY_TOKENS:
        raise UserError(f"teto da resposta: de 1 a {MAX_REPLY_TOKENS} tokens")
    if not 1 <= account.daily <= MAX_DAILY:
        raise UserError(f"teto por dia: de 1 a {MAX_DAILY} perguntas")
    if (account.renew and not KEY_RE.fullmatch(account.renew)) or account.until < 0:
        raise UserError("login guardado fora do formato")
    if account.client and not CLIENT_RE.fullmatch(account.client):
        raise UserError("login guardado fora do formato")
    return account


def expired(account: Account, now: float) -> bool:
    """Venceu e não tem como renovar: só entrando de novo."""
    return 0 < account.until <= now and not account.renew


def draft(provider: str, name: str = "", url: str = "", key: str = "", **sizes: int) -> Account:
    """Conta ainda sem modelo escolhido, para perguntar ao serviço quais existem."""
    found = PROVIDERS.get(provider)
    if found is None:
        raise UserError(f"provedor desconhecido; use um de: {', '.join(PROVIDERS)}")
    if url and found.url:
        raise UserError(f"{found.name} já tem endereço certo; para outro, use o provedor 'outro'")
    if not (url or found.url):
        raise UserError("diga o endereço do serviço")
    where = normalize_url(url or found.url)
    return check(Account(name or provider, provider, where, key.strip(), "a-escolher", **sizes))


# ---- o que fica guardado ------------------------------------------------------------------------


def secret_path(paths: Paths) -> Path:
    return paths.state_dir / "contas.json"


def _count_path(paths: Paths) -> Path:
    return paths.state_dir / "contas-uso.json"


def load(paths: Paths) -> dict[str, Account]:
    path = secret_path(paths)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["version"] != VERSION or not isinstance(data["accounts"], list):
            raise ValueError
        found = {}
        for item in data["accounts"]:
            texts = [item[k] for k in ("name", "provider", "url", "key", "model")]
            sizes = [item[k] for k in ("max_tokens", "daily")]
            if not all(isinstance(x, str) for x in texts) or not all(type(x) is int for x in sizes):
                raise ValueError
            login = {"renew": item.get("renew", ""), "client": item.get("client", "")}
            until = item.get("until", 0)
            if not all(isinstance(x, str) for x in login.values()) or type(until) is not int:
                raise ValueError
            account = check(Account(*texts, *sizes, **login, until=until))
            found[account.name] = account
        return found
    except (OSError, ValueError, KeyError, TypeError, RecursionError, UserError):
        # Sem encadear nem citar o conteúdo: tem as chaves.
        raise UserError(f"{path} ilegível ou inválido; mova o arquivo e ligue as contas") from None


def get(paths: Paths, name: str) -> Account:
    found = load(paths).get(name.removeprefix(PREFIX))
    if found is None:
        raise UserError("não existe conta com esse nome; veja: ryx accounts list")
    return found


def _write(paths: Paths, found: Mapping[str, Account]) -> None:
    items = [asdict(account) for account in found.values()]
    save_state(secret_path(paths), {"version": VERSION, "accounts": items})


def save(paths: Paths, account: Account) -> None:
    check(account)
    try:
        with exclusive(secret_path(paths).with_suffix(".lock"), LOCK_WAIT_S):
            found = load(paths)
            if account.name not in found and len(found) >= MAX_ACCOUNTS:
                raise UserError(f"o máximo é {MAX_ACCOUNTS} contas")
            _write(paths, {**found, account.name: account})
    except LockBusy as exc:
        raise UserError(f"outro ryx está mexendo nas contas; {exc}") from exc


def _edit(paths: Paths, name: str, change: Callable[[Account], Account]) -> Account:
    """Muda uma conta que existe, lendo e gravando sob a mesma trava."""
    try:
        with exclusive(secret_path(paths).with_suffix(".lock"), LOCK_WAIT_S):
            found = load(paths)
            if name not in found:
                raise UserError("não existe conta com esse nome; veja: ryx accounts list")
            found[name] = check(change(found[name]))
            _write(paths, found)
            return found[name]
    except LockBusy as exc:
        raise UserError(f"outro ryx está mexendo nas contas; {exc}") from exc


def adjust(paths: Paths, name: str, model: str, max_tokens: int, daily: int) -> Account:
    """Só o modelo e os tetos: o login pode ter sido renovado enquanto a pessoa escolhia."""
    return _edit(
        paths, name, lambda old: replace(old, model=model, max_tokens=max_tokens, daily=daily)
    )


def renewed(paths: Paths, name: str, used: str, grant: Grant | None) -> None:
    """Guarda a chave nova. Sem `grant`, o login acabou: esquece o que não serve mais."""

    def change(old: Account) -> Account:
        if old.renew != used:  # a pessoa entrou de novo no meio: vale o login dela
            return old
        if grant is None:
            return replace(old, renew="", until=min(old.until, 1))
        return replace(old, key=grant.key, renew=grant.renew or used, until=grant.until)

    _edit(paths, name, change)


def remove(paths: Paths, name: str) -> bool:
    try:
        with exclusive(secret_path(paths).with_suffix(".lock"), LOCK_WAIT_S):
            found = load(paths)
            gone = found.pop(name, None) is not None
            if gone:
                _write(paths, found)
            return gone
    except LockBusy as exc:
        raise UserError(f"outro ryx está mexendo nas contas; {exc}") from exc


# ---- teto do dia --------------------------------------------------------------------------------


def _used(path: Path, today: str) -> dict[str, int]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        counts = data["counts"]
        if not isinstance(counts, dict) or not all(type(x) is int for x in counts.values()):
            raise ValueError
        return counts if data["day"] == today else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        # Conta ilegível não libera gasto: a pessoa decide.
        raise UserError(f"{path} ilegível; apague o arquivo para zerar a conta do dia") from None


def used_today(paths: Paths) -> dict[str, int]:
    return _used(_count_path(paths), capabilities.utcnow().date().isoformat())


def spend(paths: Paths, account: Account) -> None:
    """Conta uma pergunta antes de mandar. Pergunta que falha também conta: pode ter custado."""
    path = _count_path(paths)
    today = capabilities.utcnow().date().isoformat()
    try:
        with exclusive(path.with_suffix(".lock"), LOCK_WAIT_S):
            counts = _used(path, today)
            used = counts.get(account.name, 0)
            if used >= account.daily:
                raise UserError(f"{account.name} chegou ao teto de {account.daily} perguntas hoje")
            save_state(path, {"day": today, "counts": {**counts, account.name: used + 1}})
    except LockBusy as exc:
        raise UserError(f"a conta de uso está ocupada; {exc}") from exc


# ---- login direto (OAuth com PKCE) --------------------------------------------------------------

KEY_LABEL = "KRAKEN MESH"
LOGIN_S = 600  # o código do OpenRouter vence em 10 minutos
DEFAULT_LIMIT_USD = 1


@dataclass(frozen=True)
class Login:
    """Um login em andamento. O `verifier` nunca sai deste processo antes da troca."""

    provider: str
    state: str
    verifier: str = field(repr=False)
    url: str = ""
    callback: str = ""
    client: str = ""


@dataclass(frozen=True)
class Grant:
    """O que o serviço entrega no fim do login."""

    key: str = field(repr=False)
    renew: str = field(default="", repr=False)
    until: int = 0


def read_grant(data: Mapping[str, Any], now: int) -> Grant:
    key, renew, lasts = data.get("access_token"), data.get("refresh_token"), data.get("expires_in")
    kind = data.get("token_type")
    if not isinstance(key, str) or not KEY_RE.fullmatch(key) or str(kind).lower() != "bearer":
        raise UserError("o serviço não devolveu a chave: entre de novo")
    if not isinstance(renew, str) or not KEY_RE.fullmatch(renew):
        renew = ""
    return Grant(key, renew, now + lasts if type(lasts) is int and 0 < lasts < 10**9 else 0)


def start_login(
    provider: str, callback: str = "", limit_usd: int = DEFAULT_LIMIT_USD, client: str = ""
) -> Login:
    """O endereço que a pessoa abre. Sem `callback`, o site mostra o código para colar aqui."""
    door = DOORS.get(provider)
    if door is None:
        raise UserError("esse provedor não oferece login direto a programas: use a sua chave")
    if not callback and not door.shows_code:
        raise UserError("nesse serviço o login volta para o painel: entre por lá, em IA")
    verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    query = {
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii"),
        "code_challenge_method": "S256",
    }
    if door.shows_code:
        query |= {"key_label": KEY_LABEL, "limit": str(limit_usd)}
        query |= {"callback_url": callback, "state": state} if callback else {}
    else:
        query |= {
            "response_type": "code",
            "redirect_uri": callback,
            "state": state,
            **dict(door.ask),
        }
        query |= {"client_id": client} if client else {}
        query |= {"budget": str(limit_usd)} if door.budget else {}
    url = f"{door.authorize}?{urlencode(query)}"
    return Login(provider, state, verifier, url, callback, client)


def exchange_body(login: Login, code: str) -> dict[str, str]:
    code = code.strip()
    if not CODE_RE.fullmatch(code):
        raise UserError("esse código não tem o formato esperado; copie de novo")
    body = {"code": code, "code_verifier": login.verifier}
    if DOORS[login.provider].shows_code:
        return {**body, "code_challenge_method": "S256"}
    body |= {"grant_type": "authorization_code", "redirect_uri": login.callback}
    return {**body, "client_id": login.client} if login.client else body


# ---- modelos ------------------------------------------------------------------------------------


def _free(pricing: object) -> bool | None:
    """True só com preço zero declarado; None se o serviço não diz."""
    if not isinstance(pricing, dict):
        return None
    prices = [pricing.get("prompt"), pricing.get("completion")]
    if not all(isinstance(price, str) for price in prices):
        return None
    try:
        return all(float(price) == 0 for price in prices)
    except ValueError:
        return None


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def read_models(items: object) -> list[dict[str, Any]]:
    """A lista do serviço, só com o que o ryx aceitaria de volta. Grátis primeiro."""
    found: dict[str, dict[str, Any]] = {}
    for item in items if isinstance(items, list) else []:
        name = item.get("id") if isinstance(item, dict) else None
        if not isinstance(name, str) or not MODEL_RE.fullmatch(name):
            continue
        made = item.get("output_modalities") or _dict(item.get("architecture")).get(
            "output_modalities"
        )
        if isinstance(made, list) and "text" not in made:  # imagem, voz, vetor: não conversa
            continue
        size = item.get("context_length")
        context = size if type(size) is int and size > 0 else None
        found[name] = {"id": name, "free": _free(item.get("pricing")), "context": context}
    return sorted(found.values(), key=lambda item: (item["free"] is not True, item["id"]))
