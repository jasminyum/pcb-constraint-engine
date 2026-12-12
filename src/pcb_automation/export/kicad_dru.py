"""KiCad custom design rules from an evaluated ruleset.

Lengths are written in millimetres. The text is a KiCad 6+ ``.kicad_dru`` file.
"""

from __future__ import annotations

from pcb_automation.models.schema import (
    ClearanceConstraints,
    DiffPairConstraints,
    RuleSet,
    ScopeRef,
    WidthConstraints,
)
from pcb_automation.units import MM_TO_MIL


def render_kicad_dru(ruleset: RuleSet) -> str:
    lines = ["(version 1)"]
    for rule in ruleset.rules:
        block = _rule(rule, ruleset.units)
        if block:
            lines.append(block)
    return "\n".join(lines) + "\n"


def render_rule_summary(ruleset: RuleSet) -> str:
    lines = ["Altium rule summary (lengths in mm)", ""]
    for rule in ruleset.rules:
        lines.append(
            f"{rule.kind}\t{rule.name}\t{_scope(rule.scope.scope1)} / {_scope(rule.scope.scope2)}\t{_metrics(rule, ruleset.units)}"
        )
    return "\n".join(lines) + "\n"


def _rule(rule, units: str) -> str:
    constraints = rule.constraints
    condition = _condition(rule.scope.scope1, rule.scope.scope2)
    if isinstance(constraints, ClearanceConstraints):
        gap = _mm(constraints.gap, units)
        return (
            f'(rule "{_escape(rule.name)}"\n'
            f"  (constraint clearance (min {gap}mm))\n"
            f'  (condition "{condition}")\n'
            ")"
        )
    if isinstance(constraints, WidthConstraints):
        width = _mm(constraints.preferred_width, units)
        minimum = _mm(constraints.min_width, units)
        return (
            f'(rule "{_escape(rule.name)}"\n'
            f"  (constraint track_width (min {minimum}mm) (opt {width}mm))\n"
            f'  (condition "{condition}")\n'
            ")"
        )
    if isinstance(constraints, DiffPairConstraints):
        width = _mm(constraints.preferred_width, units)
        gap = _mm(constraints.preferred_gap, units)
        return (
            f'(rule "{_escape(rule.name)}_width"\n'
            f"  (constraint track_width (opt {width}mm))\n"
            f'  (condition "{condition}")\n'
            ")\n"
            f'(rule "{_escape(rule.name)}_gap"\n'
            f"  (constraint diff_pair_gap (opt {gap}mm))\n"
            f'  (condition "{condition}")\n'
            ")"
        )
    return ""


def _condition(left: ScopeRef, right: ScopeRef) -> str:
    parts = [item for item in (_one(left, "A"), _one(right, "B")) if item]
    return " && ".join(parts) if parts else "A.Type == 'track' && B.Type == 'track'"


def _one(scope: ScopeRef, side: str) -> str:
    if scope.kind == "all":
        return ""
    if scope.kind == "net_class":
        return f"{side}.NetClass == '{scope.name}'"
    if scope.kind == "net":
        return f"{side}.NetName == '{scope.name}'"
    if scope.kind in {"diff_pair_class", "diff_pair"}:
        return f"{side}.NetClass == '{scope.name}'"
    return ""


def _scope(scope: ScopeRef) -> str:
    if scope.kind == "all":
        return "All"
    return f"{scope.kind}:{scope.name}"


def _metrics(rule, units: str) -> str:
    constraints = rule.constraints
    if isinstance(constraints, ClearanceConstraints):
        return f"gap {_mm(constraints.gap, units)} mm"
    if isinstance(constraints, WidthConstraints):
        return f"preferred width {_mm(constraints.preferred_width, units)} mm"
    if isinstance(constraints, DiffPairConstraints):
        return (
            f"width {_mm(constraints.preferred_width, units)} mm, "
            f"gap {_mm(constraints.preferred_gap, units)} mm"
        )
    return ""


def _mm(value: float, units: str) -> str:
    millimetres = float(value) / float(MM_TO_MIL) if units == "mil" else float(value)
    return f"{millimetres:.4f}".rstrip("0").rstrip(".")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')
