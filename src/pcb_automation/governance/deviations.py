"""Record designer choices that leave a team profile or a calculated rule."""

from __future__ import annotations

from dataclasses import dataclass

from pcb_automation.governance.profiles import TeamProfile
from pcb_automation.models.schema import ClearanceConstraints, RuleSet, WidthConstraints

_TOLERANCE = 1e-4


@dataclass(frozen=True)
class Deviation:
    code: str
    message: str


def clearance_gaps(ruleset: RuleSet) -> dict[str, float]:
    gaps: dict[str, float] = {}
    for rule in ruleset.rules:
        if isinstance(rule.constraints, ClearanceConstraints):
            gaps[rule.name] = float(rule.constraints.gap)
    return gaps


def preferred_widths(ruleset: RuleSet) -> dict[str, float]:
    widths: dict[str, float] = {}
    for rule in ruleset.rules:
        if isinstance(rule.constraints, WidthConstraints):
            widths[rule.name] = float(rule.constraints.preferred_width)
    return widths


def collect_deviations(
    *,
    profile: TeamProfile | None,
    force_layers: bool,
    layer_count: int | None,
    copper_oz: float | None,
    inner_copper_oz: float | None,
    min_trace: float | None,
    min_clearance: float | None,
    baseline_gaps: dict[str, float] | None,
    baseline_widths: dict[str, float] | None,
    edited_rules: list[dict] | None,
) -> list[Deviation]:
    found: list[Deviation] = []
    if force_layers and not _layer_matches_profile(profile, layer_count):
        found.append(
            Deviation(
                code="forced_layer_count",
                message=(
                    f"Forced layer count is {layer_count}. "
                    "The engine layer policy was not left in control."
                ),
            )
        )
    if profile is not None:
        found.extend(
            _profile_deltas(
                profile,
                copper_oz=copper_oz,
                inner_copper_oz=inner_copper_oz,
                min_trace=min_trace,
                min_clearance=min_clearance,
            )
        )
    found.extend(_tighter_rules(baseline_gaps or {}, baseline_widths or {}, edited_rules or []))
    return found


def _layer_matches_profile(profile: TeamProfile | None, layer_count: int | None) -> bool:
    if profile is None or layer_count is None:
        return False
    return layer_count == profile.layer_count


def _profile_deltas(
    profile: TeamProfile,
    *,
    copper_oz: float | None,
    inner_copper_oz: float | None,
    min_trace: float | None,
    min_clearance: float | None,
) -> list[Deviation]:
    found: list[Deviation] = []
    _compare_number(
        found,
        code="copper_oz",
        label="Outer copper",
        actual=copper_oz,
        expected=profile.copper_oz,
        unit="oz",
    )
    _compare_number(
        found,
        code="inner_copper_oz",
        label="Inner copper",
        actual=inner_copper_oz,
        expected=profile.inner_copper_oz,
        unit="oz",
    )
    _compare_number(
        found,
        code="min_trace",
        label="Minimum trace",
        actual=min_trace,
        expected=profile.min_trace_mm,
        unit="mm",
    )
    _compare_number(
        found,
        code="min_clearance",
        label="Minimum clearance",
        actual=min_clearance,
        expected=profile.min_clearance_mm,
        unit="mm",
    )
    return found


def _compare_number(
    found: list[Deviation],
    *,
    code: str,
    label: str,
    actual: float | None,
    expected: float | None,
    unit: str,
) -> None:
    if expected is None or actual is None:
        return
    if abs(actual - expected) <= _TOLERANCE:
        return
    found.append(
        Deviation(
            code=code,
            message=f"{label} is {actual:g} {unit}. The team profile value is {expected:g} {unit}.",
        )
    )


def _tighter_rules(
    baseline_gaps: dict[str, float],
    baseline_widths: dict[str, float],
    edited_rules: list[dict],
) -> list[Deviation]:
    found: list[Deviation] = []
    for row in edited_rules:
        name = str(row.get("name") or "")
        kind = str(row.get("kind") or "")
        if kind == "Clearance" and name in baseline_gaps:
            gap = _number(row.get("gap"))
            baseline = baseline_gaps[name]
            if gap is not None and gap < baseline - _TOLERANCE:
                found.append(
                    Deviation(
                        code="clearance_reduced",
                        message=(
                            f"{name} clearance is {gap:g}. "
                            f"The calculated value is {baseline:g}."
                        ),
                    )
                )
        if kind == "Width" and name in baseline_widths:
            width = _number(row.get("preferred_width"))
            baseline = baseline_widths[name]
            if width is not None and width < baseline - _TOLERANCE:
                found.append(
                    Deviation(
                        code="width_reduced",
                        message=(
                            f"{name} preferred width is {width:g}. "
                            f"The calculated value is {baseline:g}."
                        ),
                    )
                )
    return found


def _number(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number != number:
            return None
        return number
    return None
