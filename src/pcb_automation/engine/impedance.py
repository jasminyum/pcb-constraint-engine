"""IPC-2141A closed-form impedance for a first-pass differential pair.

Surface microstrip, as published with the IPC-2141 equations:

    Z0 = 87 / sqrt(εr + 1.41) * ln(5.98 h / (0.8 w + t))
    Zdiff = 2 Z0 (1 - 0.48 exp(-0.96 s / h))

Symmetric edge-coupled stripline:

    Z0 = 60 / sqrt(εr) * ln(1.9 b / (0.8 w + t))
    Zdiff = 2 Z0 (1 - 0.347 exp(-2.9 s / b))

Lengths share one unit. The microstrip fit is used inside 0.1 ≤ w/h ≤ 2.
Solder mask, etch factor and resin content are not in the model. A solved
pair is a starting geometry for the fabricator's field solver.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

MICROSTRIP_WH_RANGE = (0.1, 2.0)


class ImpedanceError(ValueError):
    """Geometry cannot be evaluated with the IPC-2141 formulas."""


@dataclass(frozen=True)
class DiffPairGeometry:
    structure: str
    width_mm: float
    gap_mm: float
    z0_ohm: float
    zdiff_ohm: float
    within_model_range: bool


def microstrip_z0(width_mm: float, height_mm: float, thickness_mm: float, er: float) -> float:
    _require_positive(width_mm, "width")
    _require_positive(height_mm, "dielectric height")
    _require_positive(thickness_mm, "copper thickness")
    _require_er(er)
    argument = 5.98 * height_mm / (0.8 * width_mm + thickness_mm)
    if argument <= 1:
        raise ImpedanceError("microstrip geometry is too wide for a positive Z0")
    return 87.0 / math.sqrt(er + 1.41) * math.log(argument)


def microstrip_zdiff(
    width_mm: float,
    gap_mm: float,
    height_mm: float,
    thickness_mm: float,
    er: float,
) -> float:
    _require_positive(gap_mm, "gap")
    z0 = microstrip_z0(width_mm, height_mm, thickness_mm, er)
    factor = 1.0 - 0.48 * math.exp(-0.96 * gap_mm / height_mm)
    return 2.0 * z0 * factor


def stripline_z0(width_mm: float, plane_spacing_mm: float, thickness_mm: float, er: float) -> float:
    _require_positive(width_mm, "width")
    _require_positive(plane_spacing_mm, "plane spacing")
    _require_positive(thickness_mm, "copper thickness")
    _require_er(er)
    argument = 1.9 * plane_spacing_mm / (0.8 * width_mm + thickness_mm)
    if argument <= 1:
        raise ImpedanceError("stripline geometry is too wide for a positive Z0")
    return 60.0 / math.sqrt(er) * math.log(argument)


def stripline_zdiff(
    width_mm: float,
    gap_mm: float,
    plane_spacing_mm: float,
    thickness_mm: float,
    er: float,
) -> float:
    _require_positive(gap_mm, "gap")
    z0 = stripline_z0(width_mm, plane_spacing_mm, thickness_mm, er)
    factor = 1.0 - 0.347 * math.exp(-2.9 * gap_mm / plane_spacing_mm)
    return 2.0 * z0 * factor


def solve_microstrip_diff(
    target_ohm: float,
    *,
    height_mm: float,
    thickness_mm: float,
    er: float,
    min_width_mm: float,
    min_gap_mm: float,
) -> DiffPairGeometry:
    """Search gap and width for the IPC-2141 microstrip target."""
    _require_positive(target_ohm, "target impedance")
    low_ratio, high_ratio = MICROSTRIP_WH_RANGE
    width_floor = max(min_width_mm, low_ratio * height_mm)
    width_ceiling = max(width_floor, high_ratio * height_mm)
    gap_ceiling = max(min_gap_mm, 2.0 * height_mm)
    best = _search(
        "microstrip",
        target_ohm,
        gap_min=min_gap_mm,
        gap_max=gap_ceiling,
        width_min=width_floor,
        width_max=width_ceiling,
        evaluate=lambda width, gap: _pair(
            microstrip_z0(width, height_mm, thickness_mm, er),
            microstrip_zdiff(width, gap, height_mm, thickness_mm, er),
        ),
        in_range=lambda width, _gap: low_ratio <= width / height_mm <= high_ratio,
    )
    if best is None:
        raise ImpedanceError("microstrip search did not produce a finite impedance")
    return best


def solve_stripline_diff(
    target_ohm: float,
    *,
    plane_spacing_mm: float,
    thickness_mm: float,
    er: float,
    min_width_mm: float,
    min_gap_mm: float,
) -> DiffPairGeometry:
    """Search gap and width for the IPC-2141 symmetric-stripline target."""
    _require_positive(target_ohm, "target impedance")
    width_ceiling = max(min_width_mm, 0.35 * plane_spacing_mm)
    gap_ceiling = max(min_gap_mm, plane_spacing_mm)
    best = _search(
        "stripline",
        target_ohm,
        gap_min=min_gap_mm,
        gap_max=gap_ceiling,
        width_min=min_width_mm,
        width_max=width_ceiling,
        evaluate=lambda width, gap: _pair(
            stripline_z0(width, plane_spacing_mm, thickness_mm, er),
            stripline_zdiff(width, gap, plane_spacing_mm, thickness_mm, er),
        ),
        in_range=lambda width, _gap: width / plane_spacing_mm < 0.35
        and thickness_mm / plane_spacing_mm < 0.25,
    )
    if best is None:
        raise ImpedanceError("stripline search did not produce a finite impedance")
    return best


def _pair(z0: float, zdiff: float) -> tuple[float, float]:
    return z0, zdiff


def _search(
    structure: str,
    target_ohm: float,
    *,
    gap_min: float,
    gap_max: float,
    width_min: float,
    width_max: float,
    evaluate,
    in_range,
) -> DiffPairGeometry | None:
    best: DiffPairGeometry | None = None
    gaps = _samples(gap_min, gap_max, 48)
    for gap in gaps:
        solved = _solve_width(target_ohm, gap, width_min, width_max, evaluate)
        if solved is None:
            continue
        width, z0, zdiff = solved
        candidate = DiffPairGeometry(
            structure=structure,
            width_mm=width,
            gap_mm=gap,
            z0_ohm=z0,
            zdiff_ohm=zdiff,
            within_model_range=in_range(width, gap),
        )
        best = _closer(best, candidate, target_ohm)
    if best is None:
        return None
    refined_gaps = _samples(max(gap_min, best.gap_mm * 0.85), min(gap_max, best.gap_mm * 1.15), 24)
    for gap in refined_gaps:
        solved = _solve_width(target_ohm, gap, width_min, width_max, evaluate)
        if solved is None:
            continue
        width, z0, zdiff = solved
        candidate = DiffPairGeometry(
            structure=structure,
            width_mm=width,
            gap_mm=gap,
            z0_ohm=z0,
            zdiff_ohm=zdiff,
            within_model_range=in_range(width, gap),
        )
        best = _closer(best, candidate, target_ohm)
    return best


def _solve_width(target: float, gap: float, width_min: float, width_max: float, evaluate):
    try:
        z0_lo, z_lo = evaluate(width_min, gap)
        z0_hi, z_hi = evaluate(width_max, gap)
    except ImpedanceError:
        return None
    if not all(math.isfinite(value) for value in (z0_lo, z_lo, z0_hi, z_hi)):
        return None
    if target > z_lo:
        return width_min, z0_lo, z_lo
    if target < z_hi:
        return width_max, z0_hi, z_hi
    lo = width_min
    hi = width_max
    z0 = z_lo
    zdiff = z_lo
    for _ in range(48):
        mid = (lo + hi) / 2.0
        try:
            z0, zdiff = evaluate(mid, gap)
        except ImpedanceError:
            return None
        if zdiff > target:
            lo = mid
        else:
            hi = mid
    width = (lo + hi) / 2.0
    try:
        z0, zdiff = evaluate(width, gap)
    except ImpedanceError:
        return None
    return width, z0, zdiff


def _closer(
    current: DiffPairGeometry | None,
    candidate: DiffPairGeometry,
    target: float,
) -> DiffPairGeometry:
    if current is None:
        return candidate
    current_error = abs(current.zdiff_ohm - target)
    candidate_error = abs(candidate.zdiff_ohm - target)
    if candidate.within_model_range and not current.within_model_range:
        if candidate_error <= current_error * 1.25:
            return candidate
    if current.within_model_range and not candidate.within_model_range:
        if current_error <= candidate_error * 1.25:
            return current
    if candidate_error < current_error:
        return candidate
    return current


def _samples(start: float, end: float, count: int) -> list[float]:
    if end < start:
        end = start
    if count < 2 or end == start:
        return [start]
    step = (end - start) / (count - 1)
    return [start + index * step for index in range(count)]


def _require_positive(value: float, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ImpedanceError(f"{label} must be a number")
    if value <= 0 or not math.isfinite(value):
        raise ImpedanceError(f"{label} must be a positive finite value")


def _require_er(er: float) -> None:
    if isinstance(er, bool) or not isinstance(er, (int, float)):
        raise ImpedanceError("dielectric constant must be a number")
    if er <= 1 or not math.isfinite(er):
        raise ImpedanceError("dielectric constant must be greater than 1")
