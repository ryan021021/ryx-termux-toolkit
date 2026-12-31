"""Contas de IA: cada pessoa liga as próprias, por login direto ou com a chave dela (ADR-0020).

- Login direto só pelo caminho que o provedor oferece a programas de terceiros. No OpenRouter é o
  OAuth com PKCE: a pessoa entra no site deles, escolhe o teto de gasto, e a chave nasce lá.
- Claude Code, Codex, Gemini CLI e Grok Build têm login próprio. O ryx abre o login deles e pergunta
  se deu certo; nunca lê, copia nem guarda a credencial.
- A chave fica na pasta de estado, com permissão 0600, fora do backup, e nenhum erro a cita.
- Só HTTPS, ou o próprio aparelho por IP: a chave não anda sem criptografia.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from ryx import capabilities
from ryx.locks import LockBusy, exclusive
from ryx.modules import UserError
from ryx.paths import Paths
from ryx.state import save_state

VERSION = 1
PREFIX = "conta:"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,23}")
KEY_RE = re.compile(r"[\x21-\x7e]{8,1024}")
MODEL_RE = re.compile(r"[A-Za-z0-9@~][A-Za-z0-9._:/@+~-]{0,159}")
CODE_RE = re.compile(r"[A-Za-z0-9._~+/=-]{8,512}")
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
    login: bool = False  # tem login direto para programas
    limit_field: str = "max_tokens"

    @property
    def local(self) -> bool:
        return self.url.startswith("http://")


PROVIDERS: dict[str, Provider] = {
    item.id: item
    for item in (
        Provider("openrouter", "OpenRouter", "Um login para centenas de modelos, alguns grátis.",
                 "https://openrouter.ai/api/v1", "https://openrouter.ai/keys", login=True),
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
    device: bool  # o login mostra um endereço e um código, então serve para o painel


PROGRAMS: dict[str, Program] = {
    item.command: item
    for item in (
        Program("claude", "Claude Code", ("auth", "login"), ("auth", "status"), False),
        Program("codex", "Codex CLI", ("login", "--device-auth"), ("login", "status"), True),
        Program("grok", "Grok Build", ("login", "--device-auth"), (), True),
        Program("gemini", "Gemini CLI", (), (), False),
        Program("opencode", "OpenCode", (), (), False),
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
    return account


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
            account = check(Account(*texts, *sizes))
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

AUTHORIZE_URL = "https://openrouter.ai/auth"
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


def start_login(provider: str, callback: str = "", limit_usd: int = DEFAULT_LIMIT_USD) -> Login:
    """O endereço que a pessoa abre. Sem `callback`, o site mostra o código para colar aqui."""
    if provider not in PROVIDERS or not PROVIDERS[provider].login:
        raise UserError("esse provedor não oferece login direto a programas: use a sua chave")
    verifier, state = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    query = {
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii"),
        "code_challenge_method": "S256",
        "key_label": KEY_LABEL,
        "limit": str(limit_usd),
    }
    if callback:
        query |= {"callback_url": callback, "state": state}
    return Login(provider, state, verifier, f"{AUTHORIZE_URL}?{urlencode(query)}")


def exchange_body(login: Login, code: str) -> dict[str, str]:
    code = code.strip()
    if not CODE_RE.fullmatch(code):
        raise UserError("esse código não tem o formato esperado; copie de novo")
    return {"code": code, "code_verifier": login.verifier, "code_challenge_method": "S256"}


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


def read_models(items: object) -> list[dict[str, Any]]:
    """A lista do serviço, só com o que o ryx aceitaria de volta. Grátis primeiro."""
    found: dict[str, dict[str, Any]] = {}
    for item in items if isinstance(items, list) else []:
        name = item.get("id") if isinstance(item, dict) else None
        if not isinstance(name, str) or not MODEL_RE.fullmatch(name):
            continue
        size = item.get("context_length")
        context = size if type(size) is int and size > 0 else None
        found[name] = {"id": name, "free": _free(item.get("pricing")), "context": context}
    return sorted(found.values(), key=lambda item: (item["free"] is not True, item["id"]))
