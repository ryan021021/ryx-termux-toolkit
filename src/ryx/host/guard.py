"""A guarda do servidor: um serviço que olha os outros (ADR-0024).

O supervisor já religa o programa que sai. A guarda cuida do que ele não vê: programa de
pé que parou de responder, programa que cai sem parar, aparelho que reiniciou, bateria, calor e
disco. Ela anota no diário e avisa a pessoa.

- Só religa o que já devia estar no ar. O que a pessoa parou continua parado.
- Cada aviso tem intervalo mínimo e teto por hora: celular apitando sem parar é celular ignorado.
- Sem medida, sem aviso: o que o aparelho não deixa medir não vira alarme.
"""

from __future__ import annotations

import json
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ryx.core.locks import LockBusy, exclusive
from ryx.core.outcome import UserError
from ryx.core.paths import Paths
from ryx.core.state import save_state
from ryx.host.services import FAILING, RUNNING, STOPPED, ServiceInfo
from ryx.work import journal
from ryx.work.facts import active_events
from ryx.work.scheduler import Facts

SERVICE = "guarda"
LOOK_S = 15.0
PROBE_S = 60.0
STEADY_S = 60  # programa recém-aberto ainda pode estar carregando
STRIKES = 3  # sondagens seguidas sem resposta até religar
MAX_REVIVES = 3  # por hora, por serviço
LOOP_COUNT, LOOP_S = 3, 600
REPEAT_S = 6 * 3600  # o mesmo aviso de medida
SERVICE_REPEAT_S = 1800
MAX_ALERTS = 20  # por hora, somando tudo
AWAY_S = 600  # sem a guarda por mais que isso, vale contar
LEVELS = {
    "bateria": "Bateria abaixo de 25%, fora da tomada.",
    "calor": "O aparelho passou de 42 °C.",
    "disco": "Sobram menos de 2 GB de espaço.",
    "memoria": "Sobra menos de 8% da memória.",
}


def lock_path(paths: Paths) -> Path:
    return paths.state_dir / "guarda.lock"


def memory_path(paths: Paths) -> Path:
    return paths.state_dir / "guarda.json"


def alive(paths: Paths) -> bool:
    path = lock_path(paths)
    if not path.exists():
        return False
    try:
        with exclusive(path):
            return False
    except LockBusy:
        return True


def boot_id() -> str | None:
    """Muda a cada vez que o aparelho liga. None onde o sistema não conta."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()[:64]
    except (OSError, ValueError):
        return None


@dataclass
class Eyes:
    """O que a guarda sabe olhar e fazer; os testes trocam por versões de mentira."""

    services: Callable[[], list[ServiceInfo]]
    revive: Callable[[str], object]
    probe: Callable[[str], str | None]  # o que há de errado com o app, ou None
    measure: Callable[[], tuple[Facts, int | None]]  # medidas e carga
    tell: Callable[[str], bool]  # avisa a pessoa; True se foi
    boot: Callable[[], str | None] = boot_id
    backup: Callable[[Facts, float], str | None] = lambda _facts, _now: None
    update: Callable[[Facts, float], str | None] = lambda _facts, _now: None
    heavy: Callable[[], str | None] = lambda: None  # quem mais ocupa memória
    moved: Callable[[float], None] = lambda _now: None  # conta à rede que o endereço mudou


class Guard:
    def __init__(
        self,
        paths: Paths,
        eyes: Eyes,
        logger: logging.Logger,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.paths, self.eyes, self.logger, self._clock = paths, eyes, logger, clock
        self._seen: dict[str, ServiceInfo] = {}
        self._falls: dict[str, deque[float]] = {}
        self._strikes: dict[str, int] = {}
        self._revives: dict[str, deque[float]] = {}
        self._said: dict[str, float] = {}
        self._alerts: deque[float] = deque()
        self._broken: set[str] = set()
        self._next_probe = self._next_sample = 0.0

    # ---- laço ----------------------------------------------------------------------------------

    def run(self, sleep: Callable[[float], None] = time.sleep, rounds: int | None = None) -> None:
        self.welcome()
        while rounds is None or rounds > 0:
            self.look()
            if rounds is not None:
                rounds -= 1
            sleep(LOOK_S)

    def welcome(self) -> None:
        """Conta quanto tempo o servidor ficou fora, e por quê, se der para saber."""
        now, boot = self._clock(), self.eyes.boot()
        try:
            old = json.loads(memory_path(self.paths).read_text(encoding="utf-8"))
            last, before = int(old["last"]), old.get("boot")
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            last, before = 0, None
        away = now - last
        if last and boot and before and boot != before:
            self._note("aparelho", journal.WARN, "O aparelho reiniciou e o servidor voltou "
                       f"sozinho, depois de {_span(away)}.")  # fmt: skip
        elif last and away > AWAY_S:
            self._note("aparelho", journal.WARN, f"O servidor ficou {_span(away)} parado e voltou. "
                       "O sistema deve ter fechado o programa.")  # fmt: skip
        elif not last:
            self._note("guarda", journal.INFO, "A guarda começou a olhar este servidor.")
        self._remember(now, boot)

    def _remember(self, now: float, boot: str | None) -> None:
        try:
            save_state(memory_path(self.paths), {"last": int(now), "boot": boot})
        except OSError as exc:
            self.logger.warning("guarda: não consegui gravar (%s)", type(exc).__name__)

    def look(self) -> None:
        """Uma volta. Um olho quebrado não fecha os outros."""
        now = self._clock()
        for work in (self._services, self._probes, self._measures):
            try:
                work(now)
            except (UserError, OSError, RuntimeError) as exc:
                self.logger.warning("guarda: %s", exc)
            except Exception as exc:
                self.logger.error("guarda: erro interno (%s)", type(exc).__name__)

    # ---- serviços ------------------------------------------------------------------------------

    def _services(self, now: float) -> None:
        for item in self.eyes.services():
            old = self._seen.get(item.name)
            self._seen[item.name] = item
            if item.name == SERVICE:
                continue
            came_back = (
                old is not None
                and old.state == RUNNING
                and item.state == RUNNING
                and old.pid != item.pid
            )
            fell = item.state == FAILING and (old is None or old.state != FAILING)
            if fell or came_back:
                self._fall(item, now)
            elif old is not None and old.state == RUNNING and item.state == STOPPED:
                self._note("parou", journal.INFO, f"{item.name} parou.", item.name)
                self._broken.discard(item.name)
            elif item.name in self._broken and _steady(item):
                self._broken.discard(item.name)
                self._note("voltou", journal.INFO, f"{item.name} voltou e está de pé.", item.name,
                           alert=True)  # fmt: skip

    def _fall(self, item: ServiceInfo, now: float) -> None:
        recent = self._falls.setdefault(item.name, deque(maxlen=20))
        recent.append(now)
        many = sum(moment > now - LOOP_S for moment in recent) >= LOOP_COUNT
        self._broken.add(item.name)
        if many:
            text = f"{item.name} está caindo sem parar. Veja o registro dele."
            self._note("caindo", journal.BAD, text, item.name, gap=SERVICE_REPEAT_S)
        else:
            text = f"{item.name} caiu; o supervisor religa."
            self._note("caiu", journal.WARN, text, item.name, gap=SERVICE_REPEAT_S)

    def _probes(self, now: float) -> None:
        """Pergunta a cada app se ele responde. Três silêncios seguidos, religa."""
        if now < self._next_probe:
            return
        self._next_probe = now + PROBE_S
        for name, item in list(self._seen.items()):
            if name == SERVICE or not _steady(item):
                self._strikes.pop(name, None)
                continue
            problem = self.eyes.probe(name)
            if problem is None:
                self._strikes.pop(name, None)
                continue
            self._strikes[name] = self._strikes.get(name, 0) + 1
            if self._strikes[name] < STRIKES:
                continue
            self._strikes.pop(name)
            done = self._revives.setdefault(name, deque(maxlen=MAX_REVIVES))
            if len(done) == MAX_REVIVES and done[0] > now - 3600:
                text = f"{name} não responde ({problem}) e religar não resolveu."
                self._note("mudo", journal.BAD, text, name, gap=SERVICE_REPEAT_S)
                continue
            done.append(now)
            self._broken.add(name)
            text = f"{name} estava aberto mas não respondia ({problem}); religuei."
            self._note("mudo", journal.WARN, text, name, gap=SERVICE_REPEAT_S)
            self.eyes.revive(name)
            self._seen.pop(name, None)  # o pid novo é obra da guarda, não queda

    # ---- medidas -------------------------------------------------------------------------------

    def _measures(self, now: float) -> None:
        if now < self._next_sample:
            return
        self._next_sample = now + journal.SAMPLE_S
        self._remember(now, self.eyes.boot())
        facts, load = self.eyes.measure()
        states = [item.state for item in self._seen.values()]
        values = {
            "battery": facts.battery_percent,
            "charging": None if facts.charging is None else int(facts.charging),
            "temperature": facts.temperature_c,
            "mem_free": facts.mem_available_mb,
            "mem_total": facts.mem_total_mb,
            "disk_free": facts.disk_free_mb,
            "load": load,
            "running": states.count(RUNNING),
            "failing": states.count(FAILING),
        }
        journal.sample(self.paths, values, now)
        self.eyes.moved(now)
        active = active_events(facts, False)
        for kind, text in LEVELS.items():
            if kind in active:
                who = self.eyes.heavy() if kind == "memoria" else None
                text += f" Quem mais usa: {who}." if who else ""
                self._note(kind, journal.WARN, text, gap=REPEAT_S)
        for kind, job in (("backup", self.eyes.backup), ("atualização", self.eyes.update)):
            done = job(facts, now)
            if done:
                bad = "não deu certo" in done
                self._note(kind, journal.WARN if bad else journal.INFO, done)

    # ---- avisos --------------------------------------------------------------------------------

    def _note(self, kind: str, level: str, text: str, service: str = "", gap: float = 0,
              alert: bool = False) -> None:  # fmt: skip
        """Anota, e avisa a pessoa se for sério. O mesmo assunto respeita o intervalo dele."""
        now, key = self._clock(), f"{kind}:{service}"
        if gap and now - self._said.get(key, -gap) < gap:
            return
        self._said[key] = now
        journal.note(self.paths, kind, level, text, service, now)
        self.logger.info("guarda: %s", text)
        if level == journal.INFO and not alert:
            return
        while self._alerts and self._alerts[0] <= now - 3600:
            self._alerts.popleft()
        if len(self._alerts) < MAX_ALERTS:
            self._alerts.append(now)
            try:
                self.eyes.tell(text)
            except Exception as exc:  # sem rede, o aviso fica no diário
                self.logger.warning("guarda: não consegui avisar (%s)", type(exc).__name__)


def _steady(item: ServiceInfo) -> bool:
    return item.state == RUNNING and (item.seconds or 0) >= STEADY_S


def _span(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "menos de 1 minuto"
    if minutes < 90:
        return f"{minutes} minuto{'s' * (minutes > 1)}"
    hours = round(minutes / 60)
    return f"{hours} horas" if hours < 48 else f"{round(hours / 24)} dias"


def summary(paths: Paths, now: float | None = None) -> dict[str, Any]:
    """Para o painel: a guarda está de pé, quanto o servidor ficou no ar e o que aconteceu."""
    current = time.time() if now is None else now
    rows = journal.samples(paths, 24 * 7, current)
    day = [row for row in rows if row["at"] >= current - 24 * 3600]
    return {
        "alive": alive(paths),
        "day": journal.uptime(day, current),
        "week": journal.uptime(rows, current),
        "events": journal.events(paths, 60),
    }
