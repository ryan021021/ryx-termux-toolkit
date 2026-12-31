"""Perfis do nó: os limites que o dono do aparelho escolhe em `[worker] profile`."""

from __future__ import annotations

from dataclasses import dataclass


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
