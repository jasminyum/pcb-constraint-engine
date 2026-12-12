"""Length and impedance formatting for Altium .RUL files.

Altium Import Rules expects length fields in mils. The intermediate JSON
stores lengths in the document unit (mm or mil). The millimetre-to-mil
factor is the project constant, not the rounded reciprocal of 25.4.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

MM_TO_MIL = Decimal("39.3700787")
_MIL_QUANTUM = Decimal("0.0001")
_OHM_QUANTUM = Decimal("0.000001")
SUPPORTED_UNITS = frozenset({"mm", "mil"})


class UnitError(ValueError):
    """A length or impedance value cannot be formatted for a .RUL file."""


def to_decimal(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise UnitError(f"numeric value required, got {type(value).__name__}")
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except Exception as exc:
        raise UnitError(f"invalid number: {value!r}") from exc
    if not number.is_finite():
        raise UnitError(f"non-finite number: {value!r}")
    return number


def length_to_mil(value: object, units: str) -> Decimal:
    if units not in SUPPORTED_UNITS:
        raise UnitError(f"unsupported units: {units!r}")
    amount = to_decimal(value)
    if units == "mm":
        amount *= MM_TO_MIL
    return amount.quantize(_MIL_QUANTUM, rounding=ROUND_HALF_UP)


def format_length(value: object, units: str) -> str:
    """Return an Altium length token such as ``314.9606mil`` or ``7.874mil``."""
    mils = length_to_mil(value, units)
    text = f"{mils:.4f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{text}mil"


def format_impedance(value: object) -> str:
    """Return ohms with six digits after the decimal and no unit suffix."""
    ohms = to_decimal(value).quantize(_OHM_QUANTUM, rounding=ROUND_HALF_UP)
    return f"{ohms:.6f}"
