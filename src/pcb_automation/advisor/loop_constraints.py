"""Layout targets for high di/dt and gate-drive loops.

The inductance and length figures are the bands named for this tool.
They are not extracted from board geometry and they are not IPC-2221C results.
A KiCad keep-out copies an existing engine clearance when one exists.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from pcb_automation.engine.design_input import DesignInput
from pcb_automation.engine.loop_names import name_roles
from pcb_automation.models.schema import ClearanceConstraints, RuleSet
from pcb_automation.units import MM_TO_MIL

_FAST = re.compile(r"\b(gan|sic)\b", re.IGNORECASE)
_LENGTH_MM = 20.0
_GATE_INDUCTANCE_NH = 10.0
_SI_INDUCTANCE_NH = 15.0
_FAST_INDUCTANCE_NH = 5.0


@dataclass(frozen=True)
class CriticalLoop:
    loop_type: str
    nets: tuple[str, ...]
    net_classes: tuple[str, ...]
    max_trace_length_mm: float
    target_max_inductance_nh: float
    requires_adjacent_return_plane: bool
    avoid_plane_overlap_with_sensitive_nets: tuple[str, ...]
    note: str
    checks: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "loop_type": self.loop_type,
            "nets": list(self.nets),
            "max_trace_length_mm": self.max_trace_length_mm,
            "target_max_inductance_nh": self.target_max_inductance_nh,
            "requires_adjacent_return_plane": self.requires_adjacent_return_plane,
            "avoid_plane_overlap_with_sensitive_nets": list(self.avoid_plane_overlap_with_sensitive_nets),
            "note": self.note,
        }


def analyze_loops(design: DesignInput, bom_text: str = "") -> list[CriticalLoop]:
    hits = _hits(design)
    if not hits:
        return []
    fast = _fast_technology(design, bom_text)
    sensitive = _sensitive_classes(design, _gate_classes(hits))
    loops: list[CriticalLoop] = []
    power = _select(hits, {"power", "power_return"})
    if any(item.roles & {"power"} for item in power):
        loops.append(_power_loop(power, sensitive, fast))
    gate = _select(hits, {"gate", "gate_return"})
    if any(item.roles & {"gate"} for item in gate):
        loops.append(_gate_loop(gate))
    return loops


def loop_checklist_markdown(loops: list[CriticalLoop]) -> str:
    lines = ["## Switching & Gate Loop Stray Inductance Checklist", ""]
    if not loops:
        lines.append("No switching-node or gate-loop nets were detected from the design names.")
        lines.append("")
        return "\n".join(lines)
    for loop in loops:
        title = "Power commutation loop" if loop.loop_type == "power_commutation" else "Gate drive loop"
        lines.append(f"### {title}")
        lines.append("")
        lines.append(f"Nets: {', '.join(loop.nets)}")
        lines.append("")
        for check in loop.checks:
            lines.append(f"- [ ] {check}")
        lines.append("")
    lines.append(
        "Inductance and length figures are layout targets. "
        "They are not extracted from board geometry and they are not IPC-2221C results."
    )
    lines.append("")
    return "\n".join(lines)


def render_loop_kicad(ruleset: RuleSet, loops: list[CriticalLoop]) -> str:
    if not loops:
        return ""
    blocks: list[str] = []
    seen: set[str] = set()
    for loop in loops:
        for name in loop.net_classes:
            if name in seen:
                continue
            seen.add(name)
            blocks.append(
                f'(rule "Loop_length_{_escape(name)}"\n'
                f"  (constraint length (max {_num(_LENGTH_MM)}mm))\n"
                f'  (condition "A.NetClass == \'{_escape(name)}\'")\n'
                ")"
            )
    existing = _clearance_pairs(ruleset)
    for power_class, sensitive, gap_mm, source in _keepouts(ruleset, loops):
        pair = frozenset({power_class, sensitive})
        if pair in existing:
            continue
        blocks.append(
            f'(rule "Loop_{_escape(power_class)}_{_escape(sensitive)}"\n'
            f"  (constraint clearance (min {_num(gap_mm)}mm))\n"
            f'  (condition "A.NetClass == \'{_escape(power_class)}\' && '
            f"B.NetClass == '{_escape(sensitive)}'\")\n"
            ")"
        )
        del source
    if not blocks:
        return ""
    return "\n".join(blocks) + "\n"


def render_loop_altium_notes(ruleset: RuleSet, loops: list[CriticalLoop]) -> str:
    if not loops:
        return ""
    lines = [
        "",
        "Loop layout notes",
        "These lines are review notes. They are not additional RULEKIND rows in the .RUL file.",
        "Matched/short length: gate and switching net classes, maximum 20 mm.",
        "Plane keepout: do not route sensitive nets under the switching-node copper.",
        "Return plane: keep the power-loop return on the adjacent inner layer.",
    ]
    for power_class, sensitive, gap_mm, source in _keepouts(ruleset, loops):
        lines.append(
            f"Keepout {power_class} to {sensitive}: {gap_mm:g} mm, copied from {source}."
        )
    return "\n".join(lines) + "\n"


def _power_loop(hits: list["_Hit"], sensitive: list[str], fast: bool) -> CriticalLoop:
    target = _FAST_INDUCTANCE_NH if fast else _SI_INDUCTANCE_NH
    band = "5 nH" if fast else "10–15 nH"
    technology = "GaN/SiC" if fast else "Si MOSFET/IGBT"
    has_return = any("power_return" in item.roles for item in hits)
    checks = [
        f"Power-loop inductance target is under {band} for {technology}. This value is not calculated from the layout.",
        "Place the high-frequency decoupling capacitor beside the switch. No placement distance is calculated.",
        "Keep an unbroken return plane on the layer directly under the loop (layer 2 when the board has inner layers) for flux cancellation.",
        "Use the thinnest dielectric published for the selected stackup preset. If that preset has no dielectric thickness, none is chosen here.",
        "Keep the switching-node copper to the area required by the calculated current.",
        "Do not route sensitive control nets under the switching-node copper.",
    ]
    if not has_return:
        checks.append("No PGND return net was named. Add the power-return net before treating the loop as closed.")
    note = (
        f"{technology} layout target {band}. "
        "20 mm is the short-loop length cap used for the switching net. "
        "Inductance is not extracted from geometry."
    )
    return _make("power_commutation", hits, sensitive, target, True, note, checks)


def _gate_loop(hits: list["_Hit"]) -> CriticalLoop:
    has_return = any("gate_return" in item.roles for item in hits)
    checks = [
        "Gate-loop inductance target is under 5–10 nH. This value is not calculated from the layout.",
        "Keep the gate trace and its return under 20 mm. 20 mm is the upper end of the 15–20 mm recommendation.",
        "Route the gate and the Kelvin source return as a tightly coupled parallel pair.",
        "Join the power return and the driver reference only at the Kelvin point.",
    ]
    if not has_return:
        checks.append("No Kelvin or gate-return net was named.")
    note = (
        "Gate-loop layout target 5–10 nH and 15–20 mm. "
        "The KiCad length cap is 20 mm. Inductance is not extracted from geometry."
    )
    return _make("gate_drive", hits, [], _GATE_INDUCTANCE_NH, False, note, checks)


def _make(
    loop_type: str,
    hits: list["_Hit"],
    sensitive: list[str],
    inductance_nh: float,
    return_plane: bool,
    note: str,
    checks: list[str],
) -> CriticalLoop:
    nets: list[str] = []
    classes: list[str] = []
    for item in hits:
        if item.label not in nets:
            nets.append(item.label)
        if item.net_class not in classes:
            classes.append(item.net_class)
    return CriticalLoop(
        loop_type=loop_type,
        nets=tuple(nets),
        net_classes=tuple(classes),
        max_trace_length_mm=_LENGTH_MM,
        target_max_inductance_nh=inductance_nh,
        requires_adjacent_return_plane=return_plane,
        avoid_plane_overlap_with_sensitive_nets=tuple(sensitive),
        note=note,
        checks=tuple(checks),
    )


@dataclass(frozen=True)
class _Hit:
    label: str
    net_class: str
    roles: frozenset[str]


def _hits(design: DesignInput) -> list[_Hit]:
    found: list[_Hit] = []
    groups: list[tuple[str, list[str]]] = []
    for voltage in design.voltages:
        groups.append((voltage.name, [voltage.name, *voltage.nets]))
    for current in design.currents:
        groups.append((current.net_class, [current.net_class, *current.nets]))
    for net_class, labels in groups:
        for label in labels:
            roles = _roles(label)
            if roles:
                found.append(_Hit(label, net_class, frozenset(roles)))
    return found


def _roles(name: str) -> set[str]:
    return name_roles(name)


def _select(hits: list[_Hit], roles: set[str]) -> list[_Hit]:
    return [item for item in hits if item.roles & roles]


def _gate_classes(hits: list[_Hit]) -> set[str]:
    return {item.net_class for item in hits if item.roles & {"gate", "gate_return"}}


def _sensitive_classes(design: DesignInput, gate_classes: set[str]) -> list[str]:
    names: list[str] = []
    for voltage in design.voltages:
        if voltage.name in gate_classes or voltage.kind != "selv":
            continue
        folded = voltage.name.upper()
        if voltage.volts <= 5 or "LOGIC" in folded or "MCU" in folded:
            names.append(voltage.name)
    return names


def _fast_technology(design: DesignInput, bom_text: str) -> bool:
    return _FAST.search(f"{design.project_name}\n{design.notes}\n{bom_text}") is not None


def _keepouts(ruleset: RuleSet, loops: list[CriticalLoop]) -> list[tuple[str, str, float, str]]:
    power_classes: list[str] = []
    sensitive: list[str] = []
    for loop in loops:
        if loop.loop_type != "power_commutation":
            continue
        for name in loop.net_classes:
            if name not in power_classes:
                power_classes.append(name)
        for name in loop.avoid_plane_overlap_with_sensitive_nets:
            if name not in sensitive:
                sensitive.append(name)
    found: list[tuple[str, str, float, str]] = []
    for sens in sensitive:
        source = _gap_from_power_side(ruleset, power_classes, sens)
        if source is None:
            continue
        gap_mm, rule_name = source
        for power_class in power_classes:
            found.append((power_class, sens, gap_mm, rule_name))
    return found


def _gap_from_power_side(
    ruleset: RuleSet, power_classes: list[str], sensitive: str
) -> tuple[float, str] | None:
    best: tuple[float, str] | None = None
    for rule in ruleset.rules:
        if not isinstance(rule.constraints, ClearanceConstraints):
            continue
        pair = _pair_names(rule)
        if pair is None or sensitive not in pair:
            continue
        other = next(iter(pair - {sensitive}))
        if other not in power_classes:
            continue
        gap = _to_mm(rule.constraints.gap, ruleset.units)
        if best is None or gap > best[0]:
            best = (gap, rule.name)
    return best


def _clearance_pairs(ruleset: RuleSet) -> set[frozenset[str]]:
    pairs: set[frozenset[str]] = set()
    for rule in ruleset.rules:
        if isinstance(rule.constraints, ClearanceConstraints):
            pair = _pair_names(rule)
            if pair is not None:
                pairs.add(frozenset(pair))
    return pairs


def _pair_names(rule) -> set[str] | None:
    names = []
    for scope in (rule.scope.scope1, rule.scope.scope2):
        if scope.kind == "all" or not scope.name:
            return None
        names.append(scope.name)
    return set(names)


def _to_mm(value: float, units: str) -> float:
    if units == "mil":
        return float(value) / float(MM_TO_MIL)
    return float(value)


def _num(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')
