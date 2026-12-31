"""Agentes que trabalham sozinhos neste aparelho: cada um pergunta a um modelo na sua hora.

- O agente recebe texto e devolve texto. Nada do que o modelo escreve é executado.
- O modelo não escolhe o que ler. Quem cria o agente escolhe as fontes, e o ryx junta o texto delas
  antes de perguntar. Fonte é dado, e o pedido avisa o modelo disso.
- Roda de tempos em tempos, num horário do dia ou quando algo acontece no aparelho.
- Quem vai para fora do aparelho precisa da marca da pessoa, gravada no próprio agente. A reserva
  também: só entra uma IA que a pessoa escolheu, e a resposta diz quem respondeu.
- Um por vez, com teto por dia e intervalo mínimo: bateria, calor e conta têm limite.
- Se o ryx cair, o supervisor religa e quem estava atrasado roda uma vez, não uma por hora perdida.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Sequence
from copy import deepcopy
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from ryx.ai import brains
from ryx.ai.templates import TEMPLATES
from ryx.core import capabilities
from ryx.core.locks import LockBusy, exclusive
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.state import save_state
from ryx.host import web
from ryx.host.services import NAME_RE as SERVICE_RE

VERSION = 2
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,23}")
AT_RE = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
FILE_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,79}")
MIN_EVERY, MAX_EVERY = 15, 7 * 24 * 60  # minutos
MAX_AGENTS = 50
MAX_DAILY = 96
MAX_TASK_CHARS = 2000
MAX_TEXT_CHARS = 4000
MAX_SOURCES = 6
KEPT = 20
KEPT_DAYS = 60
LOCK_WAIT_S = 5.0
SERVICE = "agentes"

EVERY = {"15": "15 minutos", "30": "30 minutos", "60": "1 hora", "180": "3 horas",
         "360": "6 horas", "720": "12 horas", "1440": "1 dia", "10080": "1 semana"}  # fmt: skip
EVENTS = {
    "bateria": "a bateria ficar abaixo de 25%, fora da tomada",
    "calor": "a bateria passar de 42 °C",
    "disco": "sobrar menos de 2 GB de disco",
    "memoria": "sobrar menos de 8% da memória",
    "servico": "um serviço cair",
}


# Campos que os agentes da versão 1 não tinham.
NEW_FIELDS: dict[str, Any] = {"reserve": "", "at": "", "event": "", "sources": [], "save": False}


def path_of(paths: Paths) -> Path:
    return paths.state_dir / "agentes.json"


def _valid(agent: object) -> bool:
    if not isinstance(agent, dict):
        return False
    texts = ("name", "brain", "reserve", "task", "day", "created_at", "at", "event")
    flags = ("enabled", "measures", "share", "heavy", "telegram", "save")
    return (
        all(isinstance(agent.get(key), str) for key in texts)
        and all(isinstance(agent.get(key), bool) for key in flags)
        and all(type(agent.get(key)) is int for key in ("every", "daily", "count"))
        and NAME_RE.fullmatch(agent["name"]) is not None
        and brains.valid(agent["brain"])
        and (agent["reserve"] == "" or brains.valid(agent["reserve"]))
        and (agent["at"] == "" or AT_RE.fullmatch(agent["at"]) is not None)
        and (agent["event"] == "" or agent["event"] in EVENTS)
        and isinstance(agent["sources"], list)
        and all(isinstance(item, str) for item in agent["sources"])
        and MIN_EVERY <= agent["every"] <= MAX_EVERY
        and 1 <= agent["daily"] <= MAX_DAILY
        and all(isinstance(agent.get(key), str | None) for key in ("last_run", "template"))
        and isinstance(agent.get("history"), list)
        and all(isinstance(item, dict) for item in agent["history"])
    )


def load(paths: Paths) -> dict[str, dict[str, Any]]:
    path = path_of(paths)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        found = data["agents"] if data["version"] in (1, VERSION) else None
        if isinstance(found, list):
            found = [{**deepcopy(NEW_FIELDS), "last_run": None, **agent} for agent in found]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        found = None
    if not isinstance(found, list) or not all(map(_valid, found)):
        raise UserError(f"{path}: formato inválido; mova o arquivo e crie os agentes de novo")
    return {agent["name"]: agent for agent in found}


def _update(paths: Paths, change: Callable[[dict[str, dict[str, Any]]], None]) -> None:
    path = path_of(paths)
    try:
        with exclusive(path.with_suffix(".lock"), LOCK_WAIT_S):
            found = load(paths)
            change(found)
            save_state(path, {"version": VERSION, "agents": list(found.values())})
    except LockBusy as exc:
        raise UserError(f"outro ryx está mexendo nos agentes; {exc}") from exc


def check_source(text: str) -> str:
    """Uma fonte: `aparelho`, `memoria`, ou `tipo:valor` com o valor no formato dele."""
    kind, _, value = text.partition(":")
    if kind in ("aparelho", "memoria") and not value:
        return kind
    if kind == "pagina":
        return f"pagina:{web.check_url(value)}"
    shapes = {"arquivo": FILE_RE, "registro": SERVICE_RE, "agente": NAME_RE}
    if kind not in shapes:
        raise UserError("fonte: use aparelho, memoria, pagina:URL, arquivo:NOME, registro:SERVIÇO "
                        "ou agente:NOME")  # fmt: skip
    if not shapes[kind].fullmatch(value) or ".." in value:
        raise UserError(f"{kind}: nome não aceito")
    return text


def make(
    name: str,
    brain: str,
    every: int = 0,
    template: str = "",
    task: str = "",
    share: bool = False,
    heavy: bool = False,
    telegram: bool = False,
    measures: bool | None = None,
    daily: int = 0,
    reserve: str = "",
    at: str = "",
    event: str = "",
    sources: Sequence[str] = (),
    save: bool = False,
    here: Callable[[str], bool] = lambda name: name == "llama",
) -> dict[str, Any]:
    """O agente conferido, ainda sem gravar. `here` diz se um modelo roda neste aparelho."""
    if not NAME_RE.fullmatch(name):
        raise UserError("nome de agente: use a-z, 0-9, - e _, até 24")
    if not brains.valid(brain) or (reserve and not brains.valid(reserve)):
        raise UserError("IA desconhecida; veja: ryx accounts list")
    if reserve == brain:
        raise UserError("a reserva precisa ser outra IA")
    if at and event:
        raise UserError("escolha um horário ou um gatilho, um dos dois")
    if at and not AT_RE.fullmatch(at):
        raise UserError("horário: use HH:MM, de 00:00 a 23:59")
    if event and event not in EVENTS:
        raise UserError(f"gatilho desconhecido; use um de: {', '.join(EVENTS)}")
    if bool(template) == bool(task.strip()):
        raise UserError("escolha um modelo pronto ou escreva o pedido, um dos dois")
    if template and template not in TEMPLATES:
        raise UserError(f"modelo pronto desconhecido; use um de: {', '.join(TEMPLATES)}")
    chosen = list(sources)
    if template:
        base = TEMPLATES[template]
        task, chosen = base.task, [*base.sources, *chosen]
        if not (every or at or event):
            at, event = base.at, base.event
        every = every or base.every
        if base.needs and not any(x.startswith(f"{base.needs}:") for x in chosen):
            raise UserError(f"{base.name} precisa de uma fonte do tipo {base.needs}")
    if measures:
        chosen.append("aparelho")
    if measures is False:
        chosen = [item for item in chosen if item != "aparelho"]
    chosen = list(dict.fromkeys(check_source(item) for item in chosen))
    if len(chosen) > MAX_SOURCES:
        raise UserError(f"no máximo {MAX_SOURCES} fontes por agente")
    if f"agente:{name}" in chosen:
        raise UserError("para o agente lembrar das próprias respostas, use a fonte memoria")
    every = every or 1440
    if not MIN_EVERY <= every <= MAX_EVERY:
        raise UserError(f"intervalo: de {MIN_EVERY} minutos a {MAX_EVERY} (uma semana)")
    if len(task) > MAX_TASK_CHARS:
        raise UserError(f"pedido maior que {MAX_TASK_CHARS} letras")
    for who in filter(None, (brain, reserve)):
        if not here(who) and not share:
            raise UserError(f"{who} manda o pedido para fora do aparelho; libere isso para criar")
        if here(who) and not heavy:
            raise UserError("modelo neste aparelho esquenta e gasta bateria; libere para criar")
    top = 1 if at else min(MAX_DAILY, max(1, 24 * 60 // every))
    if not 0 <= daily <= MAX_DAILY:
        raise UserError(f"teto por dia: de 1 a {MAX_DAILY}")
    return {
        "name": name,
        "template": template,
        "brain": brain,
        "reserve": reserve,
        "task": task.strip(),
        "every": every,
        "at": at,
        "event": event,
        "daily": daily or top,
        "sources": chosen,
        "measures": "aparelho" in chosen,
        "share": share,
        "heavy": heavy,
        "telegram": telegram,
        "save": save,
        "enabled": True,
        "created_at": capabilities.utcnow().isoformat(timespec="seconds"),
        "last_run": None,
        "day": "",
        "count": 0,
        "history": [],
    }


def refuse_new(paths: Paths, name: str) -> None:
    found = load(paths)
    if name in found:
        raise UserError(f"já existe um agente chamado {name}")
    if len(found) >= MAX_AGENTS:
        raise UserError(f"o máximo é {MAX_AGENTS} agentes")


def add(paths: Paths, agent: dict[str, Any]) -> None:
    def change(found: dict[str, dict[str, Any]]) -> None:
        if agent["name"] in found or len(found) >= MAX_AGENTS:
            raise UserError(f"não dá para criar {agent['name']}: já existe, ou chegou ao máximo")
        found[agent["name"]] = agent

    _update(paths, change)


def change(paths: Paths, agent: dict[str, Any]) -> None:
    """Troca o agente por uma versão nova dele, guardando a conta do dia e as respostas."""

    def swap(found: dict[str, dict[str, Any]]) -> None:
        old = found.get(agent["name"])
        if old is None:
            raise UserError("não existe agente com esse nome")
        kept = ("enabled", "created_at", "last_run", "day", "count", "history")
        found[agent["name"]] = {**agent, **{key: old[key] for key in kept}}

    _update(paths, swap)


def get(paths: Paths, name: str) -> dict[str, Any]:
    agent = load(paths).get(name)
    if agent is None:
        raise UserError("não existe agente com esse nome; veja: ryx agents list")
    return agent


def remove(paths: Paths, name: str) -> None:
    _update(paths, lambda found: found.pop(name, None) and None)


def switch(paths: Paths, name: str, enabled: bool) -> None:
    def change(found: dict[str, dict[str, Any]]) -> None:
        if name not in found:
            raise UserError("não existe agente com esse nome")
        found[name]["enabled"] = enabled

    _update(paths, change)


def _last(agent: dict[str, Any]) -> datetime | None:
    try:
        moment = datetime.fromisoformat(agent["last_run"] or "")
    except ValueError:
        return None
    return moment if moment.tzinfo else None


def used(agent: dict[str, Any], now: datetime) -> int:
    return agent["count"] if agent["day"] == now.date().isoformat() else 0


def _at_due(agent: dict[str, Any], since: datetime, zone: tzinfo | None) -> datetime:
    """O primeiro HH:MM do relógio do aparelho depois de `since`."""
    hour, minute = map(int, agent["at"].split(":"))
    local = since.astimezone(zone)
    due = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return due if due > local else due + timedelta(days=1)


def next_run(
    agent: dict[str, Any],
    now: datetime,
    active: Collection[str] = (),
    zone: tzinfo | None = None,
) -> datetime | None:
    """Quando roda de novo; None se estiver pausado ou à espera de algo acontecer."""
    if not agent["enabled"] or (agent["event"] and agent["event"] not in active):
        return None
    last = _last(agent)
    if last is not None and last > now:  # o relógio do aparelho voltou no tempo
        last = None
    if agent["at"]:
        since = last or datetime.fromisoformat(agent["created_at"])
        due = max(now, _at_due(agent, min(since, now), zone))
    elif last is None:
        due = now
    else:
        due = max(now, last + timedelta(minutes=agent["every"]))
    if used(agent, now) >= agent["daily"]:
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        due = max(due, midnight)
    return due


def answers_folder(paths: Paths, name: str) -> Path:
    return paths.data_dir / "agentes" / "respostas" / name


def last_answer(paths: Paths, name: str) -> str:
    said = [x for x in get(paths, name)["history"] if x.get("ok")]
    if not said:
        raise UserError(f"{name} ainda não respondeu")
    return str(said[0].get("text"))


# ---- programas de IA que a pessoa abre no terminal ----------------------------------------------


def overview(paths: Paths) -> list[dict[str, Any]]:
    now = capabilities.utcnow()
    items = []
    for agent in load(paths).values():
        due = next_run(agent, now)
        items.append(
            {
                "name": agent["name"],
                "template": TEMPLATES[agent["template"]].name
                if agent.get("template") in TEMPLATES
                else None,
                "task": agent["task"],
                "brain": agent["brain"],
                "reserve": agent["reserve"],
                "every": agent["every"],
                "at": agent["at"],
                "event": agent["event"],
                "sources": agent["sources"],
                "save": agent["save"],
                "daily": agent["daily"],
                "today": used(agent, now),
                "enabled": agent["enabled"],
                "telegram": agent["telegram"],
                "last_run": agent["last_run"],
                "next_run": due.isoformat(timespec="seconds") if due else None,
                "history": agent["history"],
            }
        )
    return items
