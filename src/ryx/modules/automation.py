"""Rotinas embutidas e fechadas: o ryx não executa comando arbitrário vindo de config.

Também cuida do início opcional no boot do Android (`ryx automation boot`).
"""

from __future__ import annotations

import argparse
import math
import os
import signal
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, fields
from typing import Any

from ryx.core import capabilities
from ryx.core.outcome import UserError, add_apply_flags, report
from ryx.core.permissions import Risk, decide, inside
from ryx.core.platform import run_status
from ryx.core.registry import Context, ModuleSpec
from ryx.core.state import StateError, load_state, update_state
from ryx.host import boot
from ryx.host.backup import BackupError, create_backup, everyday, prune_backups
from ryx.modules.diagnostics import run_checks as doctor_checks
from ryx.modules.shell import write_atomic

SPEC = ModuleSpec("automation", "Rotinas embutidas (doctor, backup-config, prune-backups)")


class BudgetError(UserError):
    """Orçamento de automação inválido: a mensagem diz o campo e o motivo."""


@dataclass(frozen=True)
class Budget:
    """Orçamento de uma automação (v2.1 §23). Todo campo é validado por `validate_budget`.

    Todos valem em `ryx automation run`:
    - `enabled`: rotina desligada não roda;
    - `require_confirmation`: rotina reversível passa a exigir --yes;
    - `cooldown_seconds`: pausa depois de cada execução, com sucesso ou falha (impede laço de falhas
      vindo do cron); só vale para rotina que grava, porque leitura não guarda histórico;
    - `require_charging`: só roda com o aparelho medido na tomada; carga não medida conta como não;
    - `allow_cellular_data`: rotina que usa rede não roda com false, porque o tipo de rede não é
      medido (nenhuma rotina embutida usa rede hoje);
    - `max_attempts`: tentativas na mesma execução, sem espera entre elas;
    - `max_runtime_seconds`: limite por tentativa via SIGALRM; onde não existe (Windows) ou fora
      da thread principal, o limite não é aplicado e a saída avisa.
    A fila (T108) usa limites próprios de cada tipo de tarefa e não lê este orçamento.
    """

    enabled: bool = False
    max_attempts: int = 1
    cooldown_seconds: int = 0
    max_runtime_seconds: int = 300
    allow_cellular_data: bool = False
    require_charging: bool = False
    require_confirmation: bool = True


# Limites inclusivos para cada campo numérico. Fora deles, o orçamento é recusado.
_INT_LIMITS: dict[str, tuple[int, int]] = {
    "max_attempts": (1, 5),
    "cooldown_seconds": (0, 86_400),
    "max_runtime_seconds": (1, 3_600),
}
_BOOL_FIELDS = tuple(f.name for f in fields(Budget) if f.type in (bool, "bool"))


def validate_budget(raw: Mapping[str, Any], routine: str = "?") -> Budget:
    """Valida um orçamento vindo de declaração.

    Chave desconhecida, tipo errado ou fora do limite é erro.
    """
    known = {f.name for f in fields(Budget)}
    unknown = sorted(set(raw) - known)
    if unknown:
        raise BudgetError(f"{routine}: campo desconhecido no orçamento: {', '.join(unknown)}")
    values: dict[str, Any] = {}
    for name, value in raw.items():
        where = f"{routine}.{name}"
        if name in _BOOL_FIELDS:
            if not isinstance(value, bool):
                raise BudgetError(f"{where}: precisa ser true ou false")
        else:
            # bool é subclasse de int em Python; true/false não podem passar como número.
            if isinstance(value, bool) or not isinstance(value, int):
                raise BudgetError(f"{where}: precisa ser inteiro")
            low, high = _INT_LIMITS[name]
            if not low <= value <= high:
                raise BudgetError(f"{where}: use de {low} a {high}")
        values[name] = value
    return Budget(**values)


@dataclass(frozen=True)
class Routine:
    name: str
    summary: str
    risk: Risk
    run: Callable[[Context], int]
    budget: Budget = Budget()
    uses_network: bool = False


class RoutineTimeout(Exception):
    """A tentativa passou de `max_runtime_seconds`."""


def _now() -> float:
    """Relógio de parede para o cooldown (trocável nos testes)."""
    return time.time()


def _doctor(ctx: Context) -> int:
    return report(ctx, doctor_checks(ctx))


def _backup_config(ctx: Context) -> int:
    try:
        result = create_backup(ctx.paths, everyday(ctx.paths))
    except BackupError as exc:
        raise UserError(str(exc)) from exc
    ctx.out(f"backup criado: {result.archive} ({result.files} arquivo(s))")
    for note in result.skipped:
        ctx.out(f"ignorado: {note}")
    return 0


def _prune(ctx: Context) -> int:
    removed = prune_backups(ctx.paths, ctx.config.get("backup", "keep"))
    ctx.out(f"{len(removed)} backup(s) antigo(s) removido(s)")
    return 0


ROUTINES = {
    r.name: r
    for r in (
        Routine(
            "doctor",
            "diagnóstico do ambiente",
            Risk.READ,
            _doctor,
            validate_budget(
                {"enabled": True, "max_runtime_seconds": 60, "require_confirmation": False},
                "doctor",
            ),
        ),
        Routine(
            "backup-config",
            "backup da config e dos agentes do ryx",
            Risk.REVERSIBLE,
            _backup_config,
            validate_budget(
                {"enabled": True, "max_runtime_seconds": 120, "require_confirmation": False},
                "backup-config",
            ),
        ),
        Routine(
            "prune-backups",
            "apaga backups além de backup.keep",
            Risk.SENSITIVE,
            _prune,
            validate_budget({"enabled": True, "max_runtime_seconds": 60}, "prune-backups"),
        ),
    )
}

# Linhas sugeridas ao `crontab`, só para rotinas com enabled=true no orçamento.
CRON_SUGGESTIONS = {
    "backup-config": "0 3 * * * ryx automation run backup-config --apply",
    "prune-backups": "30 3 * * 0 ryx automation run prune-backups --apply --yes",
}


def _effective_risk(routine: Routine) -> Risk:
    """Confirmação exigida pelo orçamento sobe rotina reversível para o caminho sensível (--yes)."""
    if routine.budget.require_confirmation and routine.risk is Risk.REVERSIBLE:
        return Risk.SENSITIVE
    return routine.risk


def _describe_budget(budget: Budget) -> str:
    state = "ligada" if budget.enabled else "desligada"
    confirm = "confirmação exigida" if budget.require_confirmation else "sem confirmação extra"
    tries = budget.max_attempts
    text = f"orçamento: {state}, {confirm}, tentativas {tries}, até {budget.max_runtime_seconds}s"
    if budget.cooldown_seconds:
        text += f", pausa de {budget.cooldown_seconds}s"
    if budget.require_charging:
        text += ", só na tomada"
    return text


def _list(ctx: Context) -> int:
    for routine in ROUTINES.values():
        budget = _describe_budget(routine.budget)
        ctx.out(f"{routine.name} [{routine.risk.value}]: {routine.summary} ({budget})")
    return 0


def _history(ctx: Context) -> dict[str, Any]:
    try:
        return load_state(ctx.paths.state_file)["automation"]
    except StateError as exc:
        raise UserError(str(exc)) from exc


def _pause_left(routine: Routine, runs: Mapping[str, Any]) -> float:
    """Segundos de pausa que faltam, nunca mais que o próprio cooldown."""
    cooldown = routine.budget.cooldown_seconds
    last = runs.get(routine.name, {}).get("last_run_at")
    if not cooldown or isinstance(last, bool) or not isinstance(last, (int, float)):
        return 0
    return min(last + cooldown - _now(), cooldown)


def _refuse_paused(routine: Routine, wait: float) -> None:
    if wait > 0:
        raise UserError(
            f"rotina em pausa: {routine.name} rodou há pouco; espere {math.ceil(wait)}s "
            f"(cooldown_seconds={routine.budget.cooldown_seconds})"
        )


def refuse_now(ctx: Context, routine: Routine) -> None:
    """Tudo o que faria `run` recusar agora, com a pausa. Só lê: é o que o painel mostra."""
    _guard(ctx, routine)
    if routine.budget.cooldown_seconds:
        _refuse_paused(routine, _pause_left(routine, _history(ctx)))


def _start_pause(ctx: Context, routine: Routine) -> None:
    """Confere e grava a pausa antes de rodar, numa trava só.

    Gravar só no fim deixaria passar o segundo processo e o que morreu no meio.
    """
    waits: list[float] = []

    def change(data: dict[str, Any]) -> None:
        runs, now = data["automation"], _now()
        waits.append(_pause_left(routine, runs))
        if waits[0] > 0:
            # Relógio que voltou: a pausa recomeça agora, em vez de durar até a hora antiga.
            entry = runs[routine.name]
            entry["last_run_at"] = min(entry["last_run_at"], now)
        else:
            runs[routine.name] = {"last_run_at": now, "last_result": "em andamento", "attempts": 0}

    try:
        update_state(ctx.paths.state_file, change)
    except (StateError, OSError) as exc:
        why = f"não gravei o início de {routine.name}, e sem isso a pausa não vale: {exc}"
        raise UserError(why) from exc
    _refuse_paused(routine, waits[0])


def _guard(ctx: Context, routine: Routine) -> None:
    """Recusa, explicando o motivo, o que o orçamento não deixa rodar agora (fora a pausa)."""
    budget = routine.budget
    if not budget.enabled:
        raise UserError(f"rotina desligada no orçamento: {routine.name} (enabled=false)")
    if budget.require_charging:
        charging, evidence = capabilities.read_charging(ctx.platform.is_termux)
        if charging is not True:
            why = "fora da tomada" if charging is False else "carga não medida"
            raise UserError(
                f"rotina exige carregador: {routine.name} "
                f"({why}: {evidence}; require_charging=true)"
            )
    if routine.uses_network and not budget.allow_cellular_data:
        raise UserError(
            f"rotina usa rede e o tipo de rede não é medido: {routine.name} "
            "(allow_cellular_data=false)"
        )


@contextmanager
def _time_limit(seconds: int) -> Iterator[bool]:
    """Interrompe a tentativa depois de `seconds`. Devolve se o limite está sendo aplicado."""
    if not hasattr(signal, "SIGALRM") or threading.current_thread() is not threading.main_thread():
        yield False
        return

    def expire(_signum: int, _frame: object) -> None:
        raise RoutineTimeout(f"tempo esgotado ({seconds}s)")

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield True
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _execute(ctx: Context, routine: Routine) -> int:
    """Roda com tentativas e limite de tempo; grava o resultado quando a rotina grava algo."""
    budget = routine.budget
    code, outcome, error = 1, "não rodou", None
    attempt = 0
    for attempt in range(1, budget.max_attempts + 1):
        error = None
        try:
            with _time_limit(budget.max_runtime_seconds) as enforced:
                if not enforced:
                    ctx.out("aviso: limite de tempo não aplicado nesta plataforma")
                code = routine.run(ctx)
            outcome = "ok" if code == 0 else f"código {code}"
        except RoutineTimeout as exc:
            code, outcome, error = 1, str(exc), UserError(f"{routine.name}: {exc}")
        except (UserError, OSError) as exc:
            code, outcome, error = 1, str(exc), exc
        if code == 0:
            break
        if attempt < budget.max_attempts:
            ctx.out(f"tentativa {attempt}/{budget.max_attempts} falhou: {outcome}; de novo")
    if routine.risk is not Risk.READ:

        def record(data: dict[str, Any]) -> None:
            data["automation"][routine.name] = {
                "last_run_at": _now(),
                "last_result": outcome,
                "attempts": attempt,
            }

        try:
            update_state(ctx.paths.state_file, record)
        except (StateError, OSError) as exc:
            ctx.out(f"aviso: não deu para gravar o histórico da rotina: {exc}")
    if error is not None:
        raise error
    return code


def _run(ctx: Context, args: argparse.Namespace) -> int:
    routine = ROUTINES.get(args.name)
    if routine is None:
        raise UserError(f"rotina desconhecida: {args.name} (veja: ryx automation list)")
    _guard(ctx, routine)
    decision = decide(_effective_risk(routine), args.apply, args.yes)
    if routine.budget.cooldown_seconds:
        if decision.execute and routine.risk is not Risk.READ:
            _start_pause(ctx, routine)
        else:
            _refuse_paused(routine, _pause_left(routine, _history(ctx)))
    if not decision.execute:
        ctx.out(f"[simulação] {routine.name}: {routine.summary} ({decision.reason})")
        return 0
    return _execute(ctx, routine)


def _crontab(ctx: Context) -> int:
    ctx.out("# Sugestão (o ryx não instala cron sozinho). Cole com: crontab -e")
    for name, line in CRON_SUGGESTIONS.items():
        if ROUTINES[name].budget.enabled:
            ctx.out(line)
    return 0


def _boot(ctx: Context, args: argparse.Namespace, status: capabilities.Status = run_status) -> int:
    path, found = boot.boot_file(ctx.paths.home), boot.inspect(ctx.paths.home)
    if args.boot_action == "status":
        ctx.out(f"{path}: {found}")
        if found == boot.MANAGED:
            ctx.out("só roda com o app Termux:Boot instalado e aberto uma vez; o ryx não confere")
            if ctx.config.get("worker", "profile") == "personal":
                ctx.out("aviso: o perfil agora é personal; tire com: ryx automation boot remove")
        return 0
    if found == boot.FOREIGN:
        raise UserError(f"{path} {found}; não mexo nele. Resolva à mão")
    if args.boot_action == "remove":
        if found == boot.MISSING:
            ctx.out(f"{path}: nada a fazer")
            return 0
        decision = decide(Risk.REVERSIBLE, args.apply, args.yes)
        if not decision.execute:
            ctx.out(f"[simulação] apagar {path} ({decision.reason})")
            return 0
        path.unlink()
        ctx.out(f"{path}: apagado")
        return 0
    prefix = ctx.platform.prefix
    if not ctx.platform.is_termux or not prefix:
        raise UserError("início no boot só existe no Termux")
    if ctx.config.get("worker", "profile") == "personal":
        raise UserError(
            "perfil personal não liga nada no boot; se este aparelho é só para tarefas, "
            'ponha [worker] profile = "worker" na config'
        )
    if not inside(ctx.paths.home, path):
        raise UserError(f"{path} aponta para fora do HOME; não gravo ali")
    text = boot.render(prefix, os.environ)
    decision = decide(Risk.SENSITIVE, args.apply, args.yes)
    if not decision.execute:
        ctx.out(f"[simulação] gravar {path} ({decision.reason}):")
        for line in text.splitlines():
            ctx.out(f"  {line}")
        return 0
    # No boot não há PYTHONPATH: sem o pacote instalado, o script falharia calado.
    result = status(["env", "-u", "PYTHONPATH", *boot.command(prefix), "--version"])
    if result is None or result[0] != 0:
        raise UserError("o ryx não está instalado no Python do Termux; rode sh install.sh antes")
    write_atomic(path, text)
    os.chmod(path, 0o700)
    ctx.out(f"{path}: gravado; roda uma vez depois de ligar o aparelho")
    ctx.out("falta instalar o app Termux:Boot e abrir uma vez; o ryx não confere isso")
    return 0


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("automation", help=SPEC.summary)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    actions.add_parser("crontab")
    run_parser = actions.add_parser("run")
    run_parser.add_argument("name")
    add_apply_flags(run_parser)
    boot_parser = actions.add_parser("boot", help="roda a fila uma vez quando o Android liga")
    boot_actions = boot_parser.add_subparsers(dest="boot_action", required=True)
    boot_actions.add_parser("status")
    for name in ("install", "remove"):
        add_apply_flags(boot_actions.add_parser(name))


def run(args: argparse.Namespace, ctx: Context) -> int:
    if args.action == "list":
        return _list(ctx)
    if args.action == "crontab":
        return _crontab(ctx)
    if args.action == "boot":
        return _boot(ctx, args)
    return _run(ctx, args)
