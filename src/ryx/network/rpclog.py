"""Log local das recusas do mesh: `state/rpc.log`, modo 0600, sem segredo e com tamanho máximo.

Quem provoca as linhas é o par, então o arquivo não pode crescer sem limite nem aceitar quebra de
linha. Falha ao gravar não atrapalha a resposta.
"""

from __future__ import annotations

import os
from contextlib import suppress
from datetime import UTC, datetime

from ryx.core.logger import redact
from ryx.core.paths import Paths
from ryx.core.text import printable

LOG_NAME = "rpc.log"
MAX_LOG_BYTES = 256 * 1024
MAX_NOTE = 600
MAX_RAW = 4 * MAX_NOTE  # a máscara é cara em texto grande, e quem escolhe o tamanho é o par


def note(paths: Paths, text: str) -> None:
    path = paths.state_dir / LOG_NAME
    stamp = datetime.now(UTC).isoformat(timespec="seconds")
    line = f"{stamp} {printable(redact(text[:MAX_RAW]), MAX_NOTE)}\n".encode()
    with suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size + len(line) > MAX_LOG_BYTES:
            os.replace(path, path.with_name(LOG_NAME + ".1"))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
