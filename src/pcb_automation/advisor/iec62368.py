"""IEC 62368-1 comparison for a mains-to-SELV barrier.

The distances are published table cells for one stated case. They are not an
interpolation and they do not replace the IPC-2221 clearance from ``evaluate``.

Case used here:
- AC mains up to and including 300 V rms, overvoltage category II
- mains transient 2500 V peak (IEC 62368-1 mains-transient table)
- pollution degree 2
- clearance at 2500 V peak: basic 1.5 mm, reinforced 3.0 mm
- creepage at 250 V rms, pollution degree 2, material group IIIa/IIIb:
  basic 2.5 mm; reinforced insulation is twice that value, 5.0 mm
- no altitude correction
"""

from __future__ import annotations

from dataclasses import dataclass

from pcb_automation.engine.design_input import DesignInput
from pcb_automation.engine.engine import EngineResult
from pcb_automation.models.schema import ClearanceConstraints
from pcb_automation.units import MM_TO_MIL

_BASIC_CLEARANCE_MM = 1.5
_REINFORCED_CLEARANCE_MM = 3.0
_BASIC_CREEPAGE_MM = 2.5
_REINFORCED_CREEPAGE_MM = 5.0

ASSUMPTIONS = (
    "IEC 62368-1, pollution degree 2, overvoltage category II, "
    "mains up to 300 V rms, 2500 V peak transient, material group IIIa/IIIb, "
    "no altitude correction. Reinforced creepage is twice the basic creepage cell."
)


@dataclass(frozen=True)
class InsulationRow:
    insulation: str
    clearance_mm: float
    creepage_mm: float


@dataclass(frozen=True)
class IecComparison:
    assumptions: str
    ipc_gap_mm: float | None
    ipc_rule: str
    rows: tuple[InsulationRow, ...]

    def markdown(self) -> str:
        ipc = f"{self.ipc_gap_mm:.3f} mm" if self.ipc_gap_mm is not None else "not calculated"
        lines = [
            "| Insulation | IEC clearance (mm) | IEC creepage (mm) | IPC-2221C functional gap |",
            "| --- | ---: | ---: | --- |",
        ]
        for row in self.rows:
            lines.append(
                f"| {row.insulation} | {row.clearance_mm:.1f} | {row.creepage_mm:.1f} | {ipc} ({self.ipc_rule}) |"
            )
        lines.append("")
        lines.append(self.assumptions)
        return "\n".join(lines)


def iec_scope_note(design: DesignInput) -> str | None:
    """Explain when a high-voltage domain is outside the one published IEC case."""
    mains = [item for item in design.voltages if item.kind == "mains_hv"]
    if not mains or not any(item.kind == "selv" for item in design.voltages):
        return None
    if _published_mains_case(mains):
        return None
    described = ", ".join(
        f"{item.name} ({item.volts:g} V {'DC' if item.waveform == 'dc' else 'AC rms'})"
        for item in mains
    )
    return (
        "IEC 62368-1 cells in this tool cover AC mains up to 300 V rms, "
        "overvoltage category II, pollution degree 2, and a 2500 V peak transient. "
        f"{described} is outside that case, so basic and reinforced clearance and creepage "
        "are not shown. IPC-2221C functional spacing is still calculated."
    )


def compare_mains_barrier(design: DesignInput, result: EngineResult) -> IecComparison | None:
    mains = [item for item in design.voltages if item.kind == "mains_hv"]
    if not _published_mains_case(mains) or not any(item.kind == "selv" for item in design.voltages):
        return None
    gap, rule = _ipc_gap(result)
    return IecComparison(
        assumptions=ASSUMPTIONS,
        ipc_gap_mm=gap,
        ipc_rule=rule,
        rows=(
            InsulationRow("Basic", _BASIC_CLEARANCE_MM, _BASIC_CREEPAGE_MM),
            InsulationRow("Reinforced", _REINFORCED_CLEARANCE_MM, _REINFORCED_CREEPAGE_MM),
        ),
    )


def _published_mains_case(mains: list) -> bool:
    if not mains:
        return False
    return all(item.waveform == "ac_rms" and item.volts <= 300 for item in mains)


def _ipc_gap(result: EngineResult) -> tuple[float | None, str]:
    chosen = None
    for rule in result.ruleset.rules:
        if rule.kind != "Clearance" or not isinstance(rule.constraints, ClearanceConstraints):
            continue
        gap = _to_mm(rule.constraints.gap, result.ruleset.units)
        if "Mains" in rule.name:
            return gap, rule.name
        if chosen is None:
            chosen = (gap, rule.name)
    if chosen is None:
        return None, "no clearance rule"
    return chosen


def _to_mm(value: float, units: str) -> float:
    if units == "mil":
        return float(value) / float(MM_TO_MIL)
    return float(value)
