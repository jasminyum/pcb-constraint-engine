"""Altium summary, KiCad rules, and the design-review sign-off.

Numbers are copied from an evaluated ruleset. This module does not size traces.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass

from pcb_automation.advisor.iec62368 import compare_mains_barrier
from pcb_automation.advisor.loop_constraints import (
    CriticalLoop,
    analyze_loops,
    loop_checklist_markdown,
    render_loop_altium_notes,
    render_loop_kicad,
)
from pcb_automation.engine.design_input import DesignInput
from pcb_automation.engine.engine import EngineResult
from pcb_automation.export.design_report import render_design_report, render_pdf
from pcb_automation.export.kicad_dru import render_kicad_dru, render_rule_summary
from pcb_automation.governance.deviations import Deviation
from pcb_automation.models.schema import (
    ClearanceConstraints,
    DiffPairConstraints,
    RuleSet,
    WidthConstraints,
)
from pcb_automation.units import MM_TO_MIL


@dataclass(frozen=True)
class Signoff:
    summary: str
    kicad_dru: str
    markdown: str
    html: str
    pdf: bytes


def build_signoff(
    design: DesignInput,
    result: EngineResult,
    deviations: list[Deviation] | None = None,
    *,
    designer: str = "",
    revision: str = "",
) -> Signoff:
    items = list(deviations or [])
    loops = analyze_loops(design)
    markdown = "\n".join(
        [
            render_design_report(design, result).rstrip(),
            "",
            _checklist(design, result, items, designer, revision),
            "",
            loop_checklist_markdown(loops),
            _deviation_section(items, designer, revision),
            "",
        ]
    )
    return Signoff(
        summary=render_rule_summary(result.ruleset) + render_loop_altium_notes(result.ruleset, loops),
        kicad_dru=render_kicad_dru(result.ruleset) + render_loop_kicad(result.ruleset, loops),
        markdown=markdown,
        html=render_signoff_html(markdown, design.project_name),
        pdf=render_pdf(markdown),
    )


def render_signoff_html(markdown: str, project_name: str = "") -> str:
    title = project_name.strip() or "Design review"
    body = html.escape(markdown)
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
        f"<title>{html.escape(title)}</title>"
        "<style>body{font-family:Segoe UI,sans-serif;background:#0f172a;color:#e2e8f0;"
        "margin:2rem;line-height:1.45}pre{white-space:pre-wrap}</style></head>"
        f"<body><pre>{body}</pre></body></html>\n"
    )


def _checklist(
    design: DesignInput,
    result: EngineResult,
    deviations: list[Deviation],
    designer: str,
    revision: str,
) -> str:
    mains = any(item.kind == "mains_hv" for item in design.voltages)
    selv = any(item.kind == "selv" for item in design.voltages)
    comparison = compare_mains_barrier(design, result)
    lines = [
        "## Pre-layout checklist",
        "",
        _box(bool(design.project_name.strip()), "Project name is set"),
        _box(bool(designer.strip()), "Designer name is set"),
        _box(bool(revision.strip()), "Revision is set"),
        _box(bool(design.voltages), "Voltage domains are entered"),
        _box(bool(design.currents), "Current loads are entered"),
        _box(bool(result.decisions), "IPC-2221C decisions were calculated"),
        _box(
            not (mains and selv) or comparison is not None,
            "IEC 62368-1 comparison is included when mains and SELV are both present",
        ),
        _box(not deviations, "No designer deviation is open"),
        "",
        "## Post-layout checklist",
        "",
        "- [ ] Finished copper weight matches this report.",
        "- [ ] Finished creepage and clearance still meet the IPC value and the IEC table.",
        "- [ ] Differential pairs still use the calculated width and gap.",
        "- [ ] Inner-layer current paths use the stated copper or the parallel-layer note.",
    ]
    return "\n".join(lines)


def _deviation_section(items: list[Deviation], designer: str, revision: str) -> str:
    who = designer.strip() or "unnamed designer"
    rev = revision.strip() or "unnumbered"
    lines = [
        "## Designer-approved deviations",
        "",
        f"Designer: {who}",
        "",
        f"Revision: {rev}",
        "",
    ]
    if not items:
        lines.append("No designer-approved deviations.")
        return "\n".join(lines)
    lines.append("These choices are outside the team profile or the calculated rule.")
    lines.append("")
    for item in items:
        lines.append(f"- {item.message}")
    return "\n".join(lines)


def _box(done: bool, label: str) -> str:
    mark = "x" if done else " "
    return f"- [{mark}] {label}"


def render_router_constraints(ruleset: RuleSet, loops: list[CriticalLoop] | None = None) -> str:
    """JSON an external auto-router can read. Lengths are millimetres."""
    payload = {
        "schema": "pcb_automation.router_constraints",
        "units": "mm",
        "purpose": "Calculated constraints for an external PCB auto-router.",
        "stackup": [
            {
                "name": layer.name,
                "function": layer.function,
                "copper_oz": layer.copper_weight_oz,
            }
            for layer in (ruleset.stackup.layers if ruleset.stackup is not None else [])
        ],
        "clearance": [],
        "track_width": [],
        "differential_pair": [],
        "critical_loops": [loop.to_dict() for loop in (loops or [])],
    }
    for rule in ruleset.rules:
        scope = {
            "scope1": _scope_name(rule.scope.scope1),
            "scope2": _scope_name(rule.scope.scope2),
        }
        constraints = rule.constraints
        if isinstance(constraints, ClearanceConstraints):
            payload["clearance"].append(
                {"name": rule.name, "gap_mm": _mm(constraints.gap, ruleset.units), **scope}
            )
        elif isinstance(constraints, WidthConstraints):
            payload["track_width"].append(
                {
                    "name": rule.name,
                    "min_mm": _mm(constraints.min_width, ruleset.units),
                    "preferred_mm": _mm(constraints.preferred_width, ruleset.units),
                    "max_mm": _mm(constraints.max_width, ruleset.units),
                    **scope,
                }
            )
        elif isinstance(constraints, DiffPairConstraints):
            payload["differential_pair"].append(
                {
                    "name": rule.name,
                    "track_width_mm": _mm(constraints.preferred_width, ruleset.units),
                    "gap_mm": _mm(constraints.preferred_gap, ruleset.units),
                    **scope,
                }
            )
    return json.dumps(payload, indent=2) + "\n"


def _scope_name(scope) -> str:
    if scope.kind == "all":
        return "All"
    return scope.name or scope.kind


def _mm(value: float, units: str) -> float:
    millimetres = float(value) / float(MM_TO_MIL) if units == "mil" else float(value)
    return round(millimetres, 4)
