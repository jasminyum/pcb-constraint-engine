"""Altium signal-layer tokens shared by the schema and the .RUL serializer.

A 32-layer Altium stack is Top + Mid Layer 1..30 + Bottom. DiffPairsRouting
repeats min/max/preferred width for every token. A Width rule exported by
Altium only repeats Mid Layer 3..30; top, mid 1, mid 2, and bottom use
MINLIMIT, PREFEREDWIDTH, and MAXLIMIT.
"""

from __future__ import annotations

LAYER_TOKENS: tuple[str, ...] = (
    "TOPLAYER",
    *(f"MIDLAYER{index}" for index in range(1, 31)),
    "BOTTOMLAYER",
)

LAYER_TOKEN_SET = frozenset(LAYER_TOKENS)
WIDTH_LAYER_TOKENS: tuple[str, ...] = tuple(f"MIDLAYER{index}" for index in range(3, 31))
