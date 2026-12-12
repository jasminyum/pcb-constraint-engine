"""IPC-2221 conductor spacing and trace-current calculations.

Spacing values are the IPC-2221C (December 2023) Table 6-1 transcription
used by KiCad's electrical-spacing calculator. Voltage is DC or AC peak.
Above 500 V the standard adds the per-volt term to the 301–500 V row.
The published check is B1 at 600 V: 0.25 mm + 100 V * 0.0025 mm/V = 0.50 mm.

Trace width is the IPC-2221 curve fit

    I = k * ΔT^0.44 * A^0.725

with k = 0.048 on external layers and k = 0.024 on internal layers.
A is the cross-section in mil². Width uses 1.378 mil per ounce, the
constant published with this curve fit. The underlying charts cover about
0.5–3 oz, 10–100 °C, 35 A and roughly 400 mil. Results outside that window
are still returned and marked extrapolated.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SPACING_COLUMNS = ("B1", "B2", "B3", "B4", "B5", "A6", "A7", "A8")

# Upper voltage of each band, then one spacing in mm per column.
_BANDS_MM: tuple[tuple[float, tuple[float, ...]], ...] = (
    (15, (0.05, 0.1, 0.1, 0.075, 0.075, 0.13, 0.13, 0.13)),
    (30, (0.05, 0.1, 0.1, 0.075, 0.075, 0.13, 0.25, 0.25)),
    (50, (0.1, 0.64, 0.64, 0.3, 0.13, 0.13, 0.4, 0.8)),
    (100, (0.1, 0.64, 1.5, 0.3, 0.13, 0.13, 0.5, 1.0)),
    (150, (0.2, 0.64, 3.2, 0.8, 0.4, 0.4, 0.8, 1.6)),
    (170, (0.2, 1.25, 3.2, 0.8, 0.4, 0.4, 0.8, 1.6)),
    (250, (0.2, 1.25, 6.4, 0.8, 0.4, 0.4, 0.8, 1.6)),
    (300, (0.2, 1.25, 12.5, 0.8, 0.4, 0.4, 0.8, 1.6)),
    (500, (0.25, 2.5, 12.5, 1.6, 0.8, 0.8, 1.5, 3.0)),
)
_PER_VOLT_MM = (0.0025, 0.005, 0.025, 0.00305, 0.00305, 0.00305, 0.00305, 0.0061)

K_EXTERNAL = 0.048
K_INTERNAL = 0.024
TEMP_EXPONENT = 0.44
AREA_EXPONENT = 0.725
MILS_PER_OZ = 1.378
MM_PER_MIL = 0.0254
CHART_MAX_CURRENT_A = 35.0
CHART_MIN_TEMP_C = 10.0
CHART_MAX_TEMP_C = 100.0
CHART_MIN_OZ = 0.5
CHART_MAX_OZ = 3.0
CHART_MAX_WIDTH_MIL = 400.0


class Ipc2221Error(ValueError):
    """An IPC-2221 input is outside the domain of the formula."""


@dataclass(frozen=True)
class TraceWidth:
    width_mm: float
    width_mil: float
    cross_section_mil2: float
    internal: bool
    extrapolated: bool
    extrapolation: tuple[str, ...]


def conductor_spacing_mm(voltage_peak: float, column: str) -> float:
    """Return Table 6-1 spacing in millimetres for a DC or peak voltage."""
    if isinstance(voltage_peak, bool) or not isinstance(voltage_peak, (int, float)):
        raise Ipc2221Error("voltage must be a number")
    if voltage_peak < 0 or not math.isfinite(voltage_peak):
        raise Ipc2221Error("voltage must be zero or a positive finite value")
    if column not in SPACING_COLUMNS:
        raise Ipc2221Error(f"unsupported IPC-2221 column: {column}")
    index = SPACING_COLUMNS.index(column)
    if voltage_peak > 500:
        base = _BANDS_MM[-1][1][index]
        return base + (voltage_peak - 500.0) * _PER_VOLT_MM[index]
    for limit, row in _BANDS_MM:
        if voltage_peak <= limit:
            return row[index]
    return _BANDS_MM[-1][1][index]


def trace_width(
    current_a: float,
    temperature_rise_c: float,
    copper_oz: float,
    *,
    internal: bool,
) -> TraceWidth:
    """Minimum trace width that keeps the IPC-2221 temperature rise."""
    _require_positive(current_a, "current")
    _require_positive(temperature_rise_c, "temperature rise")
    _require_positive(copper_oz, "copper weight")
    constant = K_INTERNAL if internal else K_EXTERNAL
    area = (current_a / (constant * temperature_rise_c**TEMP_EXPONENT)) ** (
        1.0 / AREA_EXPONENT
    )
    width_mil = area / (copper_oz * MILS_PER_OZ)
    reasons: list[str] = []
    if not CHART_MIN_TEMP_C <= temperature_rise_c <= CHART_MAX_TEMP_C:
        reasons.append("temperature rise is outside the 10–100 °C chart window")
    if current_a > CHART_MAX_CURRENT_A:
        reasons.append("current is above the 35 A chart window")
    if not CHART_MIN_OZ <= copper_oz <= CHART_MAX_OZ:
        reasons.append("copper weight is outside the 0.5–3 oz chart window")
    if width_mil > CHART_MAX_WIDTH_MIL:
        reasons.append("width is above the 400 mil chart window")
    return TraceWidth(
        width_mm=width_mil * MM_PER_MIL,
        width_mil=width_mil,
        cross_section_mil2=area,
        internal=internal,
        extrapolated=bool(reasons),
        extrapolation=tuple(reasons),
    )


def _require_positive(value: float, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Ipc2221Error(f"{label} must be a number")
    if value <= 0 or not math.isfinite(value):
        raise Ipc2221Error(f"{label} must be a positive finite value")
