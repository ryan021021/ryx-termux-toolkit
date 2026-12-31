"""O que pode dar errado na rede de aparelhos."""

from __future__ import annotations

from pathlib import Path


class MeshError(RuntimeError):
    """Erro do mesh que o usuário resolve; a mensagem diz o motivo."""


class MeshBusy(MeshError):
    """Recusa passageira: a resposta sai com `retry` e quem enviou pode repetir."""


class StoreError(MeshError):
    """Um arquivo do mesh deste nó está ilegível: `what` diz qual, sem o caminho."""

    def __init__(self, path: Path, what: str, detail: object) -> None:
        super().__init__(
            f"{path}: {what} ilegível ({detail}). Restaure de um backup ou tire o arquivo do lugar."
        )
        self.what = what


class AlreadyRevoked(MeshError):
    """O par já estava revogado e a linha dele já tinha saído."""


class SetupError(MeshError):
    """Falta algo neste nó para chamar qualquer par (ssh, identidade): nada foi enviado."""


class LinkError(MeshError):
    """O par não respondeu ou respondeu algo que não é do protocolo: não se sabe se ele agiu."""


class RefusedError(LinkError):
    """O par respondeu, mas recusou antes de ler a mensagem (relógio, revogação, formato)."""
