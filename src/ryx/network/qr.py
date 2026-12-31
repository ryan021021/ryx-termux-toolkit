"""QR code pequeno, em Python puro: maiúsculas, números e poucos sinais, com correção de nível M.

Cobre as versões 1 a 3 (até 61 caracteres), de bloco único. É o bastante para um código do mesh.
"""

from __future__ import annotations

from itertools import pairwise

CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"
SIZES = {1: (16, 10), 2: (28, 16), 3: (44, 26)}  # versão → bytes de dados, bytes de correção
ALIGN = {2: 18, 3: 22}
LEVEL_M = 0

Grid = list[list[bool]]


def _tables() -> tuple[list[int], list[int]]:
    power, log, value = [0] * 512, [0] * 256, 1
    for index in range(255):
        power[index] = power[index + 255] = value
        log[value] = index
        value = value << 1 ^ (0x11D if value & 128 else 0)
    return power, log


POWER, LOG = _tables()


def _times(a: int, b: int) -> int:
    return POWER[LOG[a] + LOG[b]] if a and b else 0


def _correction(data: list[int], count: int) -> list[int]:
    """Reed-Solomon: o resto da divisão pelo polinômio gerador."""
    maker = [1]
    for index in range(count):
        root = POWER[index]
        maker = [a ^ _times(b, root) for a, b in zip([*maker, 0], [0, *maker], strict=True)]
    rest = data + [0] * count
    for index in range(len(data)):
        lead = rest[index]
        for at, part in enumerate(maker):
            rest[index + at] ^= _times(part, lead)
    return rest[len(data) :]


def _codewords(text: str) -> tuple[int, list[int]]:
    if not text or set(text) - set(CHARS):
        raise ValueError("o QR só leva maiúsculas, números e $%*+-./: e espaço")
    bits = "0010" + f"{len(text):09b}"
    for at in range(0, len(text), 2):
        pair = text[at : at + 2]
        if len(pair) == 2:
            bits += f"{CHARS.index(pair[0]) * 45 + CHARS.index(pair[1]):011b}"
        else:
            bits += f"{CHARS.index(pair):06b}"
    version = next((v for v, (room, _) in SIZES.items() if len(bits) <= room * 8), None)
    if version is None:
        raise ValueError("texto grande demais para este QR")
    room, extra = SIZES[version]
    bits += "0" * min(4, room * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    data = [int(bits[at : at + 8], 2) for at in range(0, len(bits), 8)]
    data += [(0xEC, 0x11)[at % 2] for at in range(room - len(data))]
    return version, data + _correction(data, extra)


def _format(mask: int) -> int:
    value = LEVEL_M << 3 | mask
    rest = value << 10
    for shift in range(14, 9, -1):
        if rest >> shift & 1:
            rest ^= 0x537 << (shift - 10)
    return (value << 10 | rest) ^ 0x5412


def _frame(version: int) -> tuple[Grid, Grid]:
    """Os desenhos fixos e onde eles ficam."""
    size = 17 + 4 * version
    dark, used = ([[False] * size for _ in range(size)] for _ in range(2))

    def put(row: int, col: int, on: bool) -> None:
        if 0 <= row < size and 0 <= col < size:
            dark[row][col], used[row][col] = on, True

    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for row in range(-1, 8):
            for col in range(-1, 8):
                ring = max(abs(row - 3), abs(col - 3))
                put(top + row, left + col, ring in (0, 1, 3))
    if version in ALIGN:
        middle = ALIGN[version]
        for row in range(-2, 3):
            for col in range(-2, 3):
                put(middle + row, middle + col, max(abs(row), abs(col)) != 1)
    for at in range(8, size - 8):
        put(6, at, at % 2 == 0)
        put(at, 6, at % 2 == 0)
    for at in range(9):  # lugar do formato, preenchido depois
        for row, col in ((8, at), (at, 8)):
            if not used[row][col]:
                put(row, col, False)
    for at in range(8):
        put(8, size - 1 - at, False)
        put(size - 1 - at, 8, False)
    put(size - 8, 8, True)
    return dark, used


def _write_format(dark: Grid, mask: int) -> None:
    size, bits = len(dark), _format(mask)
    near = [(8, c) for c in (0, 1, 2, 3, 4, 5, 7, 8)] + [(r, 8) for r in (7, 5, 4, 3, 2, 1, 0)]
    far = [(size - 1 - at, 8) for at in range(7)] + [(8, size - 8 + at) for at in range(8)]
    for at in range(15):
        on = bool(bits >> (14 - at) & 1)
        for row, col in (near[at], far[at]):
            dark[row][col] = on


MASKS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, _c: r % 2 == 0,
    lambda _r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: r * c % 2 + r * c % 3 == 0,
    lambda r, c: (r * c % 2 + r * c % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + r * c % 3) % 2 == 0,
)


def _ugly(dark: Grid) -> int:
    """Quanto a máscara atrapalha o leitor: faixas longas e blocos de uma cor só."""
    total = 0
    for lines in (dark, [list(col) for col in zip(*dark, strict=True)]):
        for line in lines:
            run = 1
            for before, now in pairwise([*line, None]):
                if before == now:
                    run += 1
                    continue
                total += run - 2 if run >= 5 else 0
                run = 1
    for above, below in pairwise(dark):
        for at in range(len(dark) - 1):
            total += 3 * (above[at] == above[at + 1] == below[at] == below[at + 1])
    return total


def make(text: str) -> Grid:
    """Matriz do QR, sem a margem branca de 4 módulos que quem desenha precisa deixar."""
    version, words = _codewords(text)
    base, used = _frame(version)
    size = len(base)
    bits = [word >> shift & 1 for word in words for shift in range(7, -1, -1)]
    path, col, up = [], size - 1, True
    while col > 0:
        col -= col == 6  # a coluna do ritmo não leva dado
        for row in range(size - 1, -1, -1) if up else range(size):
            path += [(row, c) for c in (col, col - 1) if not used[row][c]]
        col, up = col - 2, not up
    best: tuple[int, Grid] | None = None
    for number, mask in enumerate(MASKS):
        dark = [list(line) for line in base]
        for at, (row, c) in enumerate(path):
            bit = bits[at] if at < len(bits) else 0
            dark[row][c] = bool(bit) != mask(row, c)
        _write_format(dark, number)
        score = _ugly(dark)
        if best is None or score < best[0]:
            best = score, dark
    assert best is not None  # há oito máscaras  # noqa: S101
    return best[1]
