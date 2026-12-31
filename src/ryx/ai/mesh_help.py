"""Um aparelho pensa pelo outro (ADR-0021): o computador ajuda o celular quando está ligado.

- Quem ajuda é que chama. O ajudante abre a conexão, espera uma pergunta, responde com um modelo do
  próprio aparelho e devolve o texto. Ele não precisa de porta aberta, endereço fixo nem servidor.
- O dono de quem pergunta libera o ajudante, com `ryx node grant PAR responder`.
- A pergunta só anda entre aparelhos da pessoa: ajudante com conta na nuvem é recusado aqui.
- Com mais de um ajudante, a melhor máquina tem a vez primeiro: ligada na tomada, sem bateria para
  gastar, com menos fila e mais memória. Se ela não pegar em poucos segundos, vale quem chegar.
- Ajudante que some no meio perde a vez, e a pergunta volta para a fila até o prazo dela.
- Nada aqui executa o que o modelo escreveu: entra texto e sai texto.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ryx.ai.adapters.colab import SYSTEM
from ryx.ai.providers import (
    CHAT,
    GENERATE,
    HEALTHY,
    UNAVAILABLE,
    ProviderError,
    Reply,
    Status,
    clean,
)
from ryx.core.locks import LockBusy, exclusive
from ryx.core.paths import Paths, mesh_files
from ryx.core.state import save_state
from ryx.core.text import printable
from ryx.network import mesh_tasks, pairing, ssh, wire
from ryx.network.errors import LinkError, MeshBusy, MeshError, RefusedError
from ryx.network.meshstore import Clock
from ryx.work import scheduler
from ryx.work.scheduler import Candidate, Verdict

VERSION = 1
KEY_RE = re.compile(r"[0-9a-f]{32}")
WAITING, TAKEN, DONE, FAILED = "WAITING", "TAKEN", "DONE", "FAILED"
MAX_WAITING = 20
MAX_ASK_BYTES = 40 * 1024  # com o envelope e o escape do JSON, cabe na mensagem do mesh
MAX_TEXT_CHARS = 24_000
MAX_TEXT_BYTES = 48 * 1024  # já em JSON, onde uma letra com acento ocupa 6 bytes
MAX_MODELS = 20
MAX_MODEL_CHARS = 120
MAX_WAIT_S = 20  # quanto o ajudante espera por pergunta numa conexão
SEEN_S = 60  # ajudante sem contato há mais que isso não conta
FIRST_TURN_S = 3  # vantagem da melhor máquina
LEASE_S = 600
BEAT_S = 20  # enquanto pensa, o ajudante avisa que continua ali
CHECK_S = 2.0
LOOK_S = 0.25
LOCK_WAIT_S = 5.0
REST_S, MAX_REST_S = 5.0, 300.0  # pausa do ajudante sem rede, dobrando a cada falha


def _root(paths: Paths) -> Path:
    return mesh_files(paths).root / "perguntas"


def _helpers_path(paths: Paths) -> Path:
    return mesh_files(paths).root / "ajudantes.json"


# ---- quem está ajudando -------------------------------------------------------------------------


@dataclass(frozen=True)
class Helper:
    peer_id: str
    name: str
    models: tuple[str, ...]
    facts: scheduler.Facts
    age_s: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "peer": self.peer_id,
            "name": self.name,
            "models": list(self.models),
            "facts": self.facts.as_dict(),
            "age_s": self.age_s,
        }


def _load_helpers(paths: Paths) -> dict[str, Any]:
    """Presença de um minuto, que se refaz sozinha: estragada, começa vazia."""
    try:
        data = json.loads(_helpers_path(paths).read_text(encoding="utf-8"))
        found = data["helpers"] if data["version"] == VERSION else {}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        found = {}
    return found if isinstance(found, dict) else {}


def _models(raw: object) -> tuple[str, ...]:
    names = [clean(name) for name in raw if isinstance(name, str)] if type(raw) is list else []
    short = (name.replace("\n", " ").strip()[:MAX_MODEL_CHARS] for name in names[:MAX_MODELS])
    return tuple(name for name in short if name)


def helpers(paths: Paths, now: Clock = time.time) -> list[Helper]:
    """Quem pode responder agora, da melhor máquina para a pior."""
    current, peers, found = int(now()), pairing.load_peers(paths), []
    for peer_id, item in _load_helpers(paths).items():
        peer = peers.get(peer_id)
        seen = item.get("seen_at") if isinstance(item, dict) else None
        if peer is None or not mesh_tasks.may_help(peer_id, peer) or type(seen) is not int:
            continue
        if 0 <= current - seen <= SEEN_S:
            facts = scheduler.read_facts(item.get("facts"))
            models = _models(item.get("models"))
            found.append(Helper(peer_id, peer["name"], models, facts, current - seen))
    ranked = scheduler.rank(
        [Candidate(x.peer_id, x.name, False, x.facts, Verdict((), ())) for x in found]
    )
    order = {candidate.node_id: number for number, candidate in enumerate(ranked)}
    return sorted(found, key=lambda helper: order[helper.peer_id])


def _note_helper(paths: Paths, peer_id: str, models: object, facts: object, now: float) -> bool:
    """Anota o contato. Sem modelo na lista é só "continuo aqui": muda a hora e devolve False."""
    names = _models(models)
    with exclusive(_root(paths) / "ajudantes.lock", LOCK_WAIT_S):
        found = _load_helpers(paths)
        fresh = {k: v for k, v in found.items() if isinstance(v, dict)}
        if names:
            measured = scheduler.read_facts(facts).as_dict()
            fresh[peer_id] = {"seen_at": int(now), "models": list(names), "facts": measured}
        elif peer_id in fresh:
            fresh[peer_id]["seen_at"] = int(now)
        save_state(_helpers_path(paths), {"version": VERSION, "helpers": fresh})
    return bool(names)


# ---- a fila de perguntas ------------------------------------------------------------------------


def _read(path: Path) -> dict[str, Any] | None:
    """Uma pergunta, ou None se ela já saiu ou o arquivo não presta."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        good = (
            data["version"] == VERSION
            and data["key"] == path.stem
            and data["state"] in (WAITING, TAKEN, DONE, FAILED)
            and all(type(data[name]) is int for name in ("created", "expires", "lease", "open_at"))
            and isinstance(data["ask"], dict)
        )
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return data if good else None


def _all(paths: Paths) -> list[dict[str, Any]]:
    try:
        files = [path for path in _root(paths).iterdir() if KEY_RE.fullmatch(path.stem)]
    except OSError:
        return []
    found = [_read(path) for path in files if path.suffix == ".json"]
    return sorted((x for x in found if x is not None), key=lambda x: (x["created"], x["key"]))


def _locked(paths: Paths) -> Any:
    return exclusive(_root(paths) / "fila.lock", LOCK_WAIT_S)


def _put(paths: Paths, item: Mapping[str, Any]) -> None:
    save_state(_root(paths) / f"{item['key']}.json", dict(item))


def _fit(messages: Sequence[Mapping[str, str]], system: str) -> list[dict[str, str]]:
    """Tira as falas mais antigas até caber numa mensagem do mesh; a pergunta sempre fica."""
    kept = [{"role": x["role"], "content": x["content"]} for x in messages]
    while len(kept) > 1 and len(json.dumps([system, kept])) > MAX_ASK_BYTES:
        del kept[0]
    if len(json.dumps([system, kept])) > MAX_ASK_BYTES:
        raise ProviderError("too_large", "a pergunta não cabe numa mensagem entre aparelhos")
    return kept


def ask(
    paths: Paths,
    messages: Sequence[Mapping[str, str]],
    max_tokens: int,
    system: str,
    timeout_s: float,
    now: Clock = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[Reply, str]:
    """Põe a pergunta na fila e espera um ajudante. Devolve a resposta e quem respondeu."""
    ready = helpers(paths, now)
    if not ready:
        raise ProviderError("unavailable", "nenhum aparelho seu está ajudando agora", True)
    body = {"system": system, "messages": _fit(messages, system), "max_tokens": max_tokens}
    start = int(now())
    item: dict[str, Any] = {
        "version": VERSION,
        "key": secrets.token_hex(16),
        "state": WAITING,
        "created": start,
        "expires": start + max(1, int(timeout_s)),
        "first": ready[0].peer_id,
        "open_at": start + (FIRST_TURN_S if len(ready) > 1 else 0),
        "helper": None,
        "lease": 0,
        "tried": [],
        "ask": body,
    }
    path = _root(paths) / f"{item['key']}.json"
    try:
        with _locked(paths):
            for old in _all(paths):  # quem perguntou e morreu não deixa pergunta para trás
                if old["expires"] < start:
                    (_root(paths) / f"{old['key']}.json").unlink(missing_ok=True)
            if len(_all(paths)) >= MAX_WAITING:
                raise ProviderError("rate_limit", "já tem perguntas demais esperando", True)
            _put(paths, item)
        check = now() + CHECK_S
        while now() < item["expires"]:
            found = _read(path)
            if found is None:
                raise ProviderError("failed", "a pergunta sumiu da fila", True)
            if found["state"] == DONE:
                reply = found.get("reply") or {}
                text, model = str(reply.get("text", "")), str(reply.get("model", ""))
                return Reply(clean(text), "unknown"), f"{reply.get('name', '?')} ({model})"
            if now() >= check:
                check = now() + CHECK_S
                if not _still_possible(paths, item["key"], now):
                    why = "os aparelhos que ajudavam saíram do ar ou não conseguiram responder"
                    raise ProviderError("unavailable", why, True)
            sleep(LOOK_S)
        raise ProviderError("timeout", "nenhum ajudante terminou a tempo", True)
    except LockBusy as exc:
        why = f"a fila de perguntas está ocupada; {exc}"
        raise ProviderError("unavailable", why, True) from exc
    finally:
        with suppress(OSError):
            path.unlink(missing_ok=True)


def _still_possible(paths: Paths, key: str, now: Clock) -> bool:
    """Devolve à fila a pergunta de quem sumiu. False se não sobrou ajudante para tentar."""
    alive = {helper.peer_id for helper in helpers(paths, now)}
    with _locked(paths):
        item = _read(_root(paths) / f"{key}.json")
        if item is None or item["state"] == DONE:
            return True
        if item["state"] == TAKEN and item["helper"] not in alive:
            item |= {"state": WAITING, "tried": [*item["tried"], item["helper"]], "open_at": 0}
            _put(paths, item)
        return item["state"] == TAKEN or bool(alive - set(item["tried"]))


def _take_one(paths: Paths, peer_id: str, current: int) -> dict[str, Any] | None:
    with _locked(paths):
        for item in _all(paths):
            if item["state"] == TAKEN and item["lease"] < current:  # o ajudante sumiu
                item |= {"state": WAITING, "tried": [*item["tried"], item["helper"]]}
            if item["state"] != WAITING or item["expires"] <= current or peer_id in item["tried"]:
                continue
            if item["first"] != peer_id and current < item["open_at"]:
                continue
            lease = min(item["expires"], current + LEASE_S)
            _put(paths, {**item, "state": TAKEN, "helper": peer_id, "lease": lease})
            return {"key": item["key"], "seconds": max(1, lease - current), **item["ask"]}
    return None


def handlers(
    paths: Paths, now: Clock = time.time, sleep: Callable[[float], None] = time.sleep
) -> dict[str, wire.Handler]:
    """O lado de quem pergunta: entrega pergunta ao ajudante e recebe a resposta."""

    def allowed(peer_id: str) -> str:
        # Relê a cada volta: tirar a liberação vale até para quem já está esperando.
        peer = pairing.load_peers(paths).get(peer_id)
        if peer is None or not mesh_tasks.may_help(peer_id, peer):
            raise MeshError("este nó não liberou você para responder por ele")
        return str(peer["name"])

    def on_take(peer_id: str, _peer: object, body: Mapping[str, Any]) -> dict[str, Any]:
        allowed(peer_id)
        wait = body["wait"]
        if type(wait) is not int or not 0 <= wait <= MAX_WAIT_S:
            raise MeshError(f"wait: de 0 a {MAX_WAIT_S} segundos")
        deadline = now() + wait
        try:
            if not _note_helper(paths, peer_id, body["models"], body["facts"], now()):
                return {"ask": None}
            while True:
                found = _take_one(paths, peer_id, int(now()))
                if found is not None or now() >= deadline:
                    return {"ask": found}
                sleep(LOOK_S)
                allowed(peer_id)
        except LockBusy as exc:
            raise MeshBusy("fila de perguntas ocupada") from exc

    def on_done(peer_id: str, _peer: object, body: Mapping[str, Any]) -> dict[str, Any]:
        name = allowed(peer_id)
        key, ok, text, model = body["key"], body["ok"], body["text"], body["model"]
        if not isinstance(key, str) or not KEY_RE.fullmatch(key) or not isinstance(ok, bool):
            raise MeshError("resposta de pergunta com formato inválido")
        if not isinstance(text, str) or not isinstance(model, str) or len(text) > MAX_TEXT_CHARS:
            raise MeshError("resposta de pergunta com formato inválido")
        try:
            with _locked(paths):
                item = _read(_root(paths) / f"{key}.json")
                if item is None or item["state"] != TAKEN or item["helper"] != peer_id:
                    return {"kept": False}  # venceu, foi cancelada ou já é de outro
                if ok and text.strip():
                    reply = {"text": text, "model": model[:MAX_MODEL_CHARS], "name": name}
                    _put(paths, {**item, "state": DONE, "reply": reply})
                else:
                    tried = [*item["tried"], peer_id]
                    _put(paths, {**item, "state": WAITING, "tried": tried, "open_at": 0})
                return {"kept": True}
        except LockBusy as exc:
            raise MeshBusy("fila de perguntas ocupada") from exc

    return {"take": on_take, "done": on_done}


# ---- como cérebro -------------------------------------------------------------------------------


class MeshBrain:
    """O modelo de outro aparelho da pessoa, escolhido na hora."""

    name = "mesh"
    supports = frozenset({GENERATE, CHAT})
    external = True  # sai deste aparelho, mas só para outro da mesma pessoa
    default_tokens = 1024
    top_tokens = 8192

    def __init__(self, paths: Paths, timeout_s: float) -> None:
        self._paths, self._timeout = paths, timeout_s
        self.answered_by = ""

    def probe(self) -> Status:
        found = helpers(self._paths)
        if not found:
            hint = "nenhum aparelho ajudando; no outro, rode: ryx node assist"
            return Status(UNAVAILABLE, hint)
        names = ", ".join(helper.name for helper in found)
        model = found[0].models[0] if found[0].models else None
        return Status(HEALTHY, f"ajudando agora: {names}", model)

    def chat(
        self, messages: Sequence[Mapping[str, str]], max_tokens: int, system: str = SYSTEM
    ) -> Reply:
        reply, who = ask(self._paths, messages, max_tokens, system, self._timeout)
        self.answered_by = who
        return reply

    def generate(self, prompt: str, max_tokens: int) -> Reply:
        return self.chat([{"role": "user", "content": prompt}], max_tokens)

    def propose(self, request: str) -> Reply:
        raise ProviderError("unsupported", "o mesh não propõe tarefa")


# ---- o lado de quem ajuda -----------------------------------------------------------------------

Think = Callable[[list[dict[str, str]], int, str], str]


def _checked(raw: object) -> dict[str, Any]:
    """A pergunta que veio do outro aparelho, conferida como entrada de fora."""
    good = (
        isinstance(raw, dict)
        and isinstance(raw.get("key"), str)
        and KEY_RE.fullmatch(raw["key"])
        and isinstance(raw.get("system"), str)
        and type(raw.get("max_tokens")) is int
        and 1 <= raw["max_tokens"] <= MeshBrain.top_tokens
        and isinstance(raw.get("messages"), list)
        and 1 <= len(raw["messages"]) <= 200
        and all(
            isinstance(x, dict)
            and x.get("role") in ("user", "assistant")
            and isinstance(x.get("content"), str)
            for x in raw["messages"]
        )
    )
    if not good:
        raise MeshError("a pergunta veio com formato inválido")
    return raw  # type: ignore[return-value]


def _short(text: str) -> str:
    """Corta pelo tamanho que o texto ocupa na mensagem, não pelo número de letras."""
    text = text[:MAX_TEXT_CHARS]
    while len(json.dumps(text)) > MAX_TEXT_BYTES:
        text = text[: len(text) * 9 // 10]
    return text


def help_once(
    paths: Paths,
    peer_id: str,
    models: Sequence[str],
    facts: scheduler.Facts,
    think: Think,
    caller: mesh_tasks.Caller = ssh.call,
    wait: int = MAX_WAIT_S,
) -> str | None:
    """Uma volta: espera uma pergunta, responde e devolve o que aconteceu; None se não havia."""
    body = {"models": list(models), "facts": facts.as_dict(), "wait": wait}
    reply = mesh_tasks.contact(paths, peer_id, "take", body, caller=caller)
    if not reply["ok"]:
        raise RefusedError(printable(reply.get("error")))
    result = reply.get("result")
    raw = result.get("ask") if isinstance(result, dict) else None
    if raw is None:
        return None
    question = _checked(raw)
    messages = [{"role": x["role"], "content": x["content"]} for x in question["messages"]]
    start, ok, text, what = time.monotonic(), True, "", "respondi"
    over = threading.Event()

    def beat() -> None:
        alive = {"models": [], "facts": {}, "wait": 0}
        while not over.wait(BEAT_S):
            with suppress(MeshError, OSError, LockBusy):
                caller(paths, peer_id, "take", body=alive)

    pulse = threading.Thread(target=beat, daemon=True)
    pulse.start()
    try:
        text = think(messages, question["max_tokens"], question["system"])
    except Exception as exc:  # a falha daqui não pode deixar o outro esperando até o prazo
        ok, what = False, f"não consegui ({type(exc).__name__})"
    finally:
        over.set()
    done = {"key": question["key"], "ok": ok, "text": _short(text), "model": models[0]}
    sent = mesh_tasks.contact(paths, peer_id, "done", done, caller=caller)
    kept = sent["ok"] and isinstance(sent.get("result"), dict) and sent["result"].get("kept")
    late = "" if kept else ", mas o outro aparelho já não esperava"
    return f"{what} em {time.monotonic() - start:.0f} s{late}"


def serve(
    paths: Paths,
    peers: Sequence[str],
    models: Callable[[], list[str]],
    facts: Callable[[], scheduler.Facts],
    refuse: Callable[[], str | None],
    think: Think,
    logger: logging.Logger,
    say: Callable[[str], None],
    stop: threading.Event | None = None,
    caller: mesh_tasks.Caller = ssh.call,
) -> None:
    """Ajuda até ser encerrado. Uma linha por par; o modelo atende um de cada vez."""
    stopped, turn = stop or threading.Event(), threading.Lock()

    def alone(messages: list[dict[str, str]], max_tokens: int, system: str) -> str:
        with turn:
            return think(messages, max_tokens, system)

    def work(peer_id: str) -> None:
        rest, last = REST_S, ""

        def tell(text: str) -> None:
            nonlocal last
            if text != last:  # o mesmo aviso não se repete a cada volta
                say(f"{peer_id}: {text}")
                logger.info("ajudante %s: %s", peer_id, text)
                last = text

        while not stopped.is_set():
            try:
                why = refuse()
                names = [] if why else models()
                if why or not names:
                    tell(why or "o modelo daqui não está pronto")
                    stopped.wait(MAX_REST_S / 5)
                    continue
                done = help_once(paths, peer_id, names, facts(), alone, caller)
                tell(done or "esperando perguntas")
                last = "" if done else last
                rest = REST_S
            except (MeshError, LinkError, OSError, LockBusy) as exc:
                tell(f"{exc}; tento de novo em {rest:.0f} s")
                # Aparelhos que caíram juntos não voltam a chamar todos no mesmo instante.
                stopped.wait(rest * (0.75 + secrets.randbelow(50) / 100))
                rest = min(rest * 2, MAX_REST_S)
            except Exception as exc:
                logger.error("ajudante: erro interno (%s)", type(exc).__name__)
                stopped.wait(MAX_REST_S)

    threads = [threading.Thread(target=work, args=(peer,), daemon=True) for peer in peers]
    for thread in threads:
        thread.start()
    while any(thread.is_alive() for thread in threads) and not stopped.wait(0.5):
        pass
