"""Manufacturing notes for an engine result.

The 0.127 mm figure is the standard-process pool used by this check (5 mil).
It is not the JLCPCB absolute minimum in ``vendors.py``. A value below that
published minimum is reported separately. No creepage distance is calculated.
"""

from __future__ import annotations

from dataclasses import dataclass

from pcb_automation.engine.design_input import DesignInput
from pcb_automation.engine.engine import EngineResult
from pcb_automation.engine.vendors import VendorError, jlcpcb_limits
from pcb_automation.models.schema import ClearanceConstraints, DiffPairConstraints, WidthConstraints
from pcb_automation.units import MM_TO_MIL

STANDARD_POOL_MM = 0.127
# A layout practicality check, not an IPC or IEC limit.
PRACTICAL_INNER_WIDTH_MM = 2.5


@dataclass(frozen=True)
class DFMWarning:
    severity: str
    title: str
    impact: str
    recommendation: str


def analyze_dfm(design: DesignInput, result: EngineResult) -> list[DFMWarning]:
    warnings: list[DFMWarning] = []
    ruleset = result.ruleset
    stackup = ruleset.stackup
    tight, below_vendor = _geometry_findings(design, ruleset.units, ruleset.rules, stackup.layer_count if stackup else 2)
    if below_vendor:
        warnings.append(
            DFMWarning(
                severity="Critical",
                title="Below the published JLCPCB trace or space minimum",
                impact=" ".join(below_vendor),
                recommendation="Raise the trace or clearance to the published capability, or choose a process that lists this geometry.",
            )
        )
    if tight:
        warnings.append(
            DFMWarning(
                severity="Warning",
                title="Below the 0.127 mm standard process pool",
                impact=(
                    "A trace or clearance under 0.127 mm (5 mil) leaves the standard production pool. "
                    "Special processing raises cost and lead time. "
                    + " ".join(tight)
                ),
                recommendation="Keep outer geometry at or above 0.127 mm when the board should stay in the standard pool.",
            )
        )
    if stackup is not None and stackup.layer_count >= 6:
        warnings.append(
            DFMWarning(
                severity="Info",
                title=f"{stackup.layer_count}-layer stackup",
                impact="Six or more layers cost more than a four-layer through-hole board and usually take longer.",
                recommendation="Use the extra layers only where the stackup policy required them. This export does not add blind or buried vias.",
            )
        )
    notes = (design.notes or "").lower()
    if "blind" in notes or "buried" in notes:
        warnings.append(
            DFMWarning(
                severity="Warning",
                title="Blind or buried vias were requested in the notes",
                impact="Blind and buried vias leave the standard through-hole process and increase fabrication cost.",
                recommendation="Confirm the via span with the fabricator. The stackup file does not define blind or buried vias.",
            )
        )
    wide_inner = _wide_inner_traces(ruleset.units, ruleset.rules)
    if wide_inner:
        warnings.append(
            DFMWarning(
                severity="Warning",
                title="Inner trace is wider than 2.5 mm",
                impact=(
                    "An inner trace wider than 2.5 mm is hard to route. "
                    + " ".join(wide_inner)
                ),
                recommendation="Raise the copper weight (1 oz or 2 oz) or split the current across parallel layers with stitching vias.",
            )
        )
    if _ac_mains(design) and _has_selv(design):
        warnings.append(
            DFMWarning(
                severity="Warning",
                title="Mains isolation slot",
                impact=(
                    "A mains-to-SELV board often needs a milled slot so the creepage path is longer than the air gap. "
                    "The clearance rule is IPC-2221C functional spacing, not an IEC 62368-1 distance."
                ),
                recommendation="Add the slot in the board outline and confirm the creepage distance in the safety standard.",
            )
        )
    elif _hv_dc(design) and _low_voltage_control(design):
        warnings.append(
            DFMWarning(
                severity="Warning",
                title="High-voltage DC creepage check",
                impact=(
                    "A high-voltage DC to low-voltage control boundary may require a milled isolation slot "
                    "or wider creepage depending on the applicable product safety standard "
                    "(e.g., IEC 62368-1 / IEC 61800-5-1)."
                ),
                recommendation="Confirm the creepage path for this DC boundary in the product safety standard. This check does not calculate that distance.",
            )
        )
    return warnings


def _ac_mains(design: DesignInput) -> bool:
    return any(item.kind == "mains_hv" and item.waveform == "ac_rms" for item in design.voltages)


def _has_selv(design: DesignInput) -> bool:
    return any(item.kind == "selv" for item in design.voltages)


def _hv_dc(design: DesignInput) -> bool:
    return any(item.waveform == "dc" and item.volts >= 60 for item in design.voltages)


def _low_voltage_control(design: DesignInput) -> bool:
    markers = ("LOGIC", "GATE", "DRV", "CONTROL")
    for item in design.voltages:
        if item.kind != "selv" or item.volts >= 60:
            continue
        folded = f"{item.name} {' '.join(item.nets)}".upper()
        if any(marker in folded for marker in markers):
            return True
    return False


def _geometry_findings(design: DesignInput, units: str, rules, layer_count: int) -> tuple[list[str], list[str]]:
    floor = _vendor_floor_mm(design, layer_count)
    tight: list[str] = []
    below: list[str] = []
    for rule in rules:
        for label, value in _lengths(rule):
            millimetres = _to_mm(value, units)
            if floor is not None and millimetres < floor:
                below.append(f"{rule.name} {label} is {millimetres:.3f} mm.")
            elif millimetres < STANDARD_POOL_MM:
                tight.append(f"{rule.name} {label} is {millimetres:.3f} mm.")
    return tight, below


def _lengths(rule) -> list[tuple[str, float]]:
    constraints = rule.constraints
    if isinstance(constraints, ClearanceConstraints):
        return [("gap", constraints.gap)]
    if isinstance(constraints, WidthConstraints):
        return [("preferred width", constraints.preferred_width), ("minimum width", constraints.min_width)]
    if isinstance(constraints, DiffPairConstraints):
        return [
            ("preferred width", constraints.preferred_width),
            ("preferred gap", constraints.preferred_gap),
        ]
    return []


def _wide_inner_traces(units: str, rules) -> list[str]:
    found: list[str] = []
    for rule in rules:
        constraints = rule.constraints
        if not isinstance(constraints, WidthConstraints):
            continue
        widest = 0.0
        for token, layer in constraints.layer_widths.items():
            if token in {"TOPLAYER", "BOTTOMLAYER"}:
                continue
            widest = max(widest, _to_mm(layer.preferred_width, units))
        if widest > PRACTICAL_INNER_WIDTH_MM:
            found.append(f"{rule.name} inner preferred width is {widest:.3f} mm.")
    return found


def _vendor_floor_mm(design: DesignInput, layer_count: int) -> float | None:
    if (design.manufacturer or "").lower() != "jlcpcb":
        return None
    try:
        limits = jlcpcb_limits(layer_count, design.copper_oz)
    except VendorError:
        return None
    return limits.min_trace_mm


def _to_mm(value: float, units: str) -> float:
    if units == "mil":
        return float(value) / float(MM_TO_MIL)
    return float(value)
