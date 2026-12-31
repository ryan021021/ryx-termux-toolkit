"""Agendador (v2.1 fase 3, ADR-0008): quem pode rodar uma tarefa e quem é a melhor escolha.

Só regras, sem rede nem disco. Primeiro elimina (`refusals`), depois ordena (`rank`), e cada
decisão sai com o motivo. A mesma `refusals` roda nos dois lados: em quem escolhe, com o que o
par anunciou, e em quem recebe, com as próprias medidas. Quem protege o aparelho é o segundo.

Medida ausente é `None` e continua desconhecida: tarefa leve passa com aviso, pesada é recusada.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, replace
from typing import Any

from ryx.core.capabilities import SUPPORTED, TEMPORARILY_UNAVAILABLE, UNKNOWN

LIGHT = "light"
HEAVY = "heavy"


@dataclass(frozen=True)
class Requirements:
    """O que um tipo de tarefa exige do nó."""

    weight: str = HEAVY  # tipo que não declara o peso é tratado como pesado
    min_memory_mb: int = 0
    min_disk_mb: int = 0
    capabilities: tuple[str, ...] = ()


@dataclass(frozen=True)
class Profile:
    """Limites que o dono do aparelho escolhe em `[worker] profile`."""

    rank: int  # menor é preferido
    heavy: bool
    min_battery_percent: int
    max_temperature_c: float
    reserve_memory_mb: int
    max_open_tasks: int


# Números iniciais, conservadores; nenhum foi calibrado em aparelho real ainda.
PROFILES: dict[str, Profile] = {
    "personal": Profile(2, False, 50, 38.0, 256, 2),
    "worker": Profile(1, True, 30, 42.0, 128, 5),
    "dedicated": Profile(0, True, 20, 45.0, 64, 10),
}


# O Android chama de "pouca RAM" o aparelho de até 2 GB; o kernel mostra um pouco menos que isso.
LOW_MEMORY_MB = 2048


@dataclass(frozen=True)
class Facts:
    """O que se sabe de um nó agora. `None` é "não medido", nunca zero."""

    profile: str | None = None
    mobile: bool | None = None
    mem_available_mb: int | None = None
    disk_free_mb: int | None = None
    battery_percent: int | None = None
    charging: bool | None = None
    temperature_c: float | None = None
    open_tasks: int | None = None
    mem_total_mb: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {field.name: getattr(self, field.name) for field in fields(self)}


def _number(value: object, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if low <= value <= high else None  # NaN não passa em comparação nenhuma


def _count(value: object, high: int = 2**40) -> int | None:
    number = _number(value, 0, high)
    return None if number is None else int(number)


def percent(value: object) -> int | None:
    return _count(value, 100)


def temperature(value: object) -> float | None:
    number = _number(value, -40, 150)
    return None if number is None else float(number)


def read_facts(raw: object) -> Facts:
    """Lê o que um par anunciou. Campo ausente, de outro tipo ou absurdo vira desconhecido."""
    data = raw if isinstance(raw, dict) else {}
    profile = data.get("profile")
    mobile, charging = data.get("mobile"), data.get("charging")
    return Facts(
        profile=profile if isinstance(profile, str) and profile in PROFILES else None,
        mobile=mobile if isinstance(mobile, bool) else None,
        mem_available_mb=_count(data.get("mem_available_mb")),
        disk_free_mb=_count(data.get("disk_free_mb")),
        battery_percent=percent(data.get("battery_percent")),
        charging=charging if isinstance(charging, bool) else None,
        temperature_c=temperature(data.get("temperature_c")),
        open_tasks=_count(data.get("open_tasks")),
        mem_total_mb=_count(data.get("mem_total_mb")),
    )


def limits(facts: Facts) -> Profile | None:
    """Limites do perfil, apertados em aparelho de pouca memória: nada pesado, uma tarefa por vez.

    None se o perfil for desconhecido. Memória total não medida não aperta nem afrouxa.
    """
    profile = PROFILES.get(facts.profile or "")
    if profile is None or facts.mem_total_mb is None or facts.mem_total_mb > LOW_MEMORY_MB:
        return profile
    return replace(profile, heavy=False, max_open_tasks=1)


@dataclass(frozen=True)
class Refusal:
    """Motivo de exclusão. `retry` diz se esperar pode resolver (bateria, memória, fila)."""

    code: str
    detail: str
    retry: bool = False


@dataclass(frozen=True)
class Verdict:
    refusals: tuple[Refusal, ...]
    unknown: tuple[str, ...]  # medidas que faltaram e não impediram

    @property
    def ok(self) -> bool:
        return not self.refusals

    @property
    def retry(self) -> bool:
        """Só vale a pena repetir se todos os motivos forem passageiros."""
        return bool(self.refusals) and all(reason.retry for reason in self.refusals)


def judge(needs: Requirements, facts: Facts, capabilities: Mapping[str, str]) -> Verdict:
    """Elegibilidade: capacidade, perfil, memória, disco, bateria, temperatura e fila."""
    profile = limits(facts)
    if profile is None:
        return Verdict((Refusal("perfil", "perfil do nó desconhecido"),), ())
    refused: list[Refusal] = []
    unknown: list[str] = []
    light = needs.weight == LIGHT

    def missing(name: str) -> None:
        if light:
            unknown.append(name)
        else:
            refused.append(Refusal(name, f"{name} não medida, e a tarefa é pesada", True))

    for name in needs.capabilities:
        state = capabilities.get(name, UNKNOWN)
        if state != SUPPORTED:
            later = state == TEMPORARILY_UNAVAILABLE
            refused.append(Refusal("capacidade", f"{name} está {state}", later))
    if not light and not profile.heavy:
        why = " em aparelho de pouca memória" if PROFILES[facts.profile or ""].heavy else ""
        detail = f"perfil {facts.profile} não aceita tarefa pesada{why}"
        refused.append(Refusal("perfil", detail))

    wanted = needs.min_memory_mb + profile.reserve_memory_mb
    if facts.mem_available_mb is None:
        missing("memória")
    elif facts.mem_available_mb < wanted:
        detail = f"{facts.mem_available_mb} MB livres de memória, precisa de {wanted}"
        refused.append(Refusal("memória", detail, True))
    if facts.disk_free_mb is None:
        missing("disco")
    elif facts.disk_free_mb < needs.min_disk_mb:
        detail = f"{facts.disk_free_mb} MB livres em disco, precisa de {needs.min_disk_mb}"
        refused.append(Refusal("disco", detail, True))

    # Bateria e temperatura só contam em aparelho móvel; sem saber se é móvel, conta como móvel.
    if facts.mobile is not False:
        if facts.charging is not True:
            if facts.battery_percent is None:
                missing("bateria")
            elif facts.battery_percent < profile.min_battery_percent:
                detail = (
                    f"bateria em {facts.battery_percent}% fora da tomada, "
                    f"mínimo {profile.min_battery_percent}%"
                )
                refused.append(Refusal("bateria", detail, True))
        if facts.temperature_c is None:
            missing("temperatura")
        elif facts.temperature_c > profile.max_temperature_c:
            detail = f"bateria a {facts.temperature_c:g} °C, máximo {profile.max_temperature_c:g}"
            refused.append(Refusal("temperatura", detail, True))

    if facts.open_tasks is None:
        missing("fila")
    elif facts.open_tasks >= profile.max_open_tasks:
        detail = f"{facts.open_tasks} tarefas abertas, máximo {profile.max_open_tasks}"
        refused.append(Refusal("fila", detail, True))
    return Verdict(tuple(refused), tuple(unknown))


@dataclass(frozen=True)
class Candidate:
    """Um nó avaliado."""

    node_id: str
    name: str
    local: bool
    facts: Facts
    verdict: Verdict

    @property
    def ok(self) -> bool:
        return self.verdict.ok


def excluded(node_id: str, name: str, code: str, detail: str, retry: bool = False) -> Candidate:
    """Nó eliminado antes de medir: sem permissão, fora do ar ou dado que não pode sair."""
    return Candidate(node_id, name, False, Facts(), Verdict((Refusal(code, detail, retry),), ()))


def _preference(candidate: Candidate) -> tuple[Any, ...]:
    """Ordem fixa: poupar aparelho pessoal, energia, transferência, certeza, fila, memória, id."""
    facts = candidate.facts
    return (
        PROFILES[facts.profile or "personal"].rank,
        facts.mobile is not False and facts.charging is not True,
        not candidate.local,
        len(candidate.verdict.unknown),
        facts.open_tasks if facts.open_tasks is not None else math.inf,
        -(facts.mem_available_mb or 0),
        candidate.node_id,
    )


def rank(candidates: Sequence[Candidate]) -> list[Candidate]:
    """Só os elegíveis, do melhor para o pior. A mesma entrada dá sempre a mesma ordem."""
    return sorted((c for c in candidates if c.ok), key=_preference)


def explain(candidate: Candidate) -> str:
    """Por que o nó foi aceito ou excluído, numa linha."""
    if not candidate.ok:
        return "excluído: " + "; ".join(reason.detail for reason in candidate.verdict.refusals)
    facts = candidate.facts
    parts = [f"perfil {facts.profile}", "este nó" if candidate.local else "pela rede"]
    if facts.mobile is not False:
        parts.append("na tomada" if facts.charging else "na bateria ou sem medida de carga")
    if facts.open_tasks is not None:
        parts.append(f"{facts.open_tasks} tarefas abertas")
    if facts.mem_available_mb is not None:
        parts.append(f"{facts.mem_available_mb} MB livres")
    if candidate.verdict.unknown:
        parts.append("não medido: " + ", ".join(candidate.verdict.unknown))
    return "serve: " + ", ".join(parts)
