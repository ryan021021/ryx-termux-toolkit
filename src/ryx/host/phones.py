"""O que muda de um celular Android para outro: marca, chip, versão e o que segura o Termux vivo.

As dicas por marca vêm de dontkillmyapp.com (consultado em 31/12/2026). O Android não deixa o Termux
ler se elas já foram seguidas, então aparecem como dica, nunca como conferido.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from ryx.core.outcome import OK, WARN, Check
from ryx.core.platform import PlatformInfo, run_text
from ryx.core.text import printable
from ryx.host import processes

ANY_TIP = "nas configurações do app Termux, em Bateria, escolha 'Sem restrições'"
_AUTOSTART = "ligue 'Início automático' para o Termux"
_BACKGROUND = "permita 'Início automático' e atividade em segundo plano"
_MANUAL = "em 'Inicialização de apps', passe o Termux para manual"
_MASTER = "no Phone Master, em 'Início automático', libere o Termux"
VENDOR_TIPS = {
    "samsung": "em Bateria, tire o Termux de 'Apps em suspensão'",
    "xiaomi": _AUTOSTART,
    "redmi": _AUTOSTART,
    "poco": _AUTOSTART,
    "huawei": _MANUAL,
    "honor": _MANUAL,
    "oppo": _BACKGROUND,
    "realme": _BACKGROUND,
    "oneplus": _BACKGROUND,
    "vivo": "permita 'Início automático' e consumo alto em segundo plano",
    "motorola": "em Bateria, desligue 'Melhorar bateria enquanto inativo'",
    "asus": "no Gerenciador, em PowerMaster, desligue 'Limpar em suspensão' e o bloqueio de início",
    "tecno": _MASTER,
    "infinix": _MASTER,
    "itel": _MASTER,
    "sony": "não use o modo STAMINA em 'Priorizar bateria'",
    "lenovo": "na lista de apps recentes, tranque o Termux no cadeado",
}
# A partir do Android 12, o sistema encerra os processos filhos que passarem de 32, somando todos os
# apps (README do termux-app, termux/termux-app#2366).
CHILD_SDK, CHILD_LIMIT, CHILD_WARN = 31, 32, 22
CHILD_TIP = (
    "nas Opções do desenvolvedor, ligue 'Desativar restrições de processos filhos' (Android 14 ou "
    "mais novo)"
)
OLD_SDK = 24  # o repositório atual do Termux pede Android 7
LOW_RAM_MB = 2048
Runner = Callable[[list[str]], str | None]


@dataclass(frozen=True)
class Phone:
    brand: str | None
    model: str | None
    chip: str | None
    abi: str | None
    android: str | None
    sdk: int | None
    ram_mb: int | None
    cores: int | None
    termux: str | None
    source: str | None  # de onde veio o app do Termux


def _ram_mb(path: Path = Path("/proc/meminfo")) -> int | None:
    try:
        found = re.search(r"^MemTotal:\s+(\d+) kB", path.read_text(encoding="ascii"), re.M)
    except (OSError, UnicodeDecodeError):
        return None
    return int(found[1]) // 1024 if found else None


def look(
    platform: PlatformInfo, env: Mapping[str, str] | None = None, runner: Runner = run_text
) -> Phone:
    env = os.environ if env is None else env

    def prop(name: str) -> str | None:
        text = printable((runner(["getprop", name]) or "").strip(), 60)
        return text if text and text.lower() != "unknown" else None

    maker, soc = prop("ro.soc.manufacturer"), prop("ro.soc.model")
    return Phone(
        brand=prop("ro.product.brand") or prop("ro.product.manufacturer"),
        model=prop("ro.product.marketname") or prop("ro.product.model"),
        chip=" ".join(part for part in (maker, soc) if part) or None,
        abi=prop("ro.product.cpu.abi"),
        android=platform.android_release,
        sdk=platform.android_sdk,
        ram_mb=_ram_mb(),
        cores=os.cpu_count(),
        termux=platform.termux_version,
        source=printable(env.get("TERMUX_APK_RELEASE", ""), 40) or None,
    )


def tip(brand: str | None) -> str:
    extra = VENDOR_TIPS.get((brand or "").strip().lower())
    return f"{ANY_TIP}; e {extra}" if extra else ANY_TIP


def slug(phone: Phone) -> str:
    """Apelido para o mesh: minúsculas, números e '-', até 32 letras."""
    text = re.sub(r"[^a-z0-9]+", "-", f"{phone.brand or ''} {phone.model or ''}".lower())
    return text.strip("-")[:32].strip("-") or "celular"


def checks(phone: Phone, children: int | None = None) -> list[Check]:
    found = []
    if phone.source and "PLAY" in phone.source.upper():
        found.append(
            Check(
                "origem do Termux",
                WARN,
                "da Play Store, uma versão à parte e com menos recursos",
                "prefira a do F-Droid ou do GitHub; copie seus arquivos antes de trocar",
            )
        )
    elif phone.source:
        found.append(Check("origem do Termux", OK, phone.source))
    if phone.sdk is not None and phone.sdk < OLD_SDK:
        found.append(Check("versão do Android", WARN, "antiga demais para os pacotes atuais"))
    if phone.abi and not phone.abi.startswith("arm64"):
        found.append(
            Check("processador", WARN, f"{phone.abi}: alguns apps da loja só existem em arm64")
        )
    if phone.ram_mb is not None and phone.ram_mb < LOW_RAM_MB:
        found.append(Check("memória", WARN, "pouca; use IA pela internet e poucos apps no ar"))
    if phone.sdk is not None and phone.sdk >= CHILD_SDK:
        count = len(processes.read() or []) if children is None else children
        busy = count >= CHILD_WARN
        text = (
            f"{count} do Termux; o Android encerra o que passar de {CHILD_LIMIT}, somando os apps"
        )
        found.append(Check("processos filhos", WARN if busy else OK, text, CHILD_TIP))
    found.append(
        Check("bateria", WARN, "o Android não deixa medir; confira à mão", tip(phone.brand))
    )
    return found
