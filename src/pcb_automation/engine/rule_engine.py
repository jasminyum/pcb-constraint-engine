"""Read-only view of an engine result for the cockpit.

Trace width and clearance are still calculated by ``engine.evaluate``.
This module only reads those results for the metric cards.
"""

from __future__ import annotations

from dataclasses import dataclass

from pcb_automation.advisor.loop_constraints import CriticalLoop, analyze_loops
from pcb_automation.engine.engine import Decision, EngineError, EngineResult, evaluate
from pcb_automation.models.schema import ClearanceConstraints, WidthConstraints

__all__ = [
    "CriticalLoop",
    "Decision",
    "EngineError",
    "EngineResult",
    "Kpi",
    "analyze_loops",
    "evaluate",
    "kpi_cards",
]


@dataclass(frozen=True)
class Kpi:
    label: str
    value: str


def kpi_cards(result: EngineResult | None) -> list[Kpi]:
    if result is None:
        return [
            Kpi("Layers", "—"),
            Kpi("HV-LV clearance", "—"),
            Kpi("Min spacing", "—"),
            Kpi("Max current track", "—"),
        ]
    ruleset = result.ruleset
    unit = ruleset.units
    layers = ruleset.stackup.layer_count if ruleset.stackup is not None else "—"
    return [
        Kpi("Layers", str(layers)),
        Kpi("HV-LV clearance", _hv_clearance(ruleset, unit)),
        Kpi("Min spacing", _min_spacing(ruleset, unit)),
        Kpi("Max current track", _max_current_track(ruleset, unit)),
    ]


def _hv_clearance(ruleset, unit: str) -> str:
    gaps = [
        rule.constraints.gap
        for rule in ruleset.rules
        if isinstance(rule.constraints, ClearanceConstraints) and "Mains" in rule.name
    ]
    if not gaps:
        return "—"
    return _length(min(gaps), unit)


def _min_spacing(ruleset, unit: str) -> str:
    gaps = [
        rule.constraints.gap
        for rule in ruleset.rules
        if isinstance(rule.constraints, ClearanceConstraints)
    ]
    if not gaps:
        return "—"
    return _length(min(gaps), unit)


def _max_current_track(ruleset, unit: str) -> str:
    widths = [
        rule.constraints.preferred_width
        for rule in ruleset.rules
        if isinstance(rule.constraints, WidthConstraints) and rule.name != "Width_All"
    ]
    if not widths:
        widths = [
            rule.constraints.preferred_width
            for rule in ruleset.rules
            if isinstance(rule.constraints, WidthConstraints)
        ]
    if not widths:
        return "—"
    return _length(max(widths), unit)


def _length(value: float, unit: str) -> str:
    return f"{value:.4g} {unit}"
