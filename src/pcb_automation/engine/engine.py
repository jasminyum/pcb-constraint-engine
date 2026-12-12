"""Turn a design request into an approved-form RuleSet and a decision record.

IPC-2221 supplies clearance and current-carrying width. IPC-2141 supplies a
first-pass differential geometry. IEC shock-protection distances are not
calculated. Every non-standard choice is named in a decision.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from decimal import Decimal

from pcb_automation.altium_layers import LAYER_TOKENS
from pcb_automation.engine.design_input import (
    DesignInput,
    InterfaceInput,
    VoltageDomain,
)
from pcb_automation.engine.impedance import (
    MICROSTRIP_WH_RANGE,
    DiffPairGeometry,
    solve_microstrip_diff,
    solve_stripline_diff,
)
from pcb_automation.engine.ipc2221 import (
    MILS_PER_OZ,
    MM_PER_MIL,
    TraceWidth,
    conductor_spacing_mm,
    trace_width,
)
from pcb_automation.engine.policy import (
    DEFAULT_MAX_UNCOUPLED_LENGTH_MM,
    INTERFACE_DIFF_OHM,
    INTERFACE_DIFF_SOURCE,
    PLANE_TRACE_WIDTH_MM,
    ROUTING_MAX_WIDTH_MM,
)
from pcb_automation.engine.stackup import StackupError, plan_stackup
from pcb_automation.engine.vendors import (
    FabricationLimits,
    StackupPreset,
    VendorError,
    default_stackup_preset,
    resolve_fabrication,
)
from pcb_automation.models.schema import (
    ClearanceConstraints,
    DesignRule,
    DiffPairClass,
    DiffPairConstraints,
    LayerClass,
    LayerWidth,
    Meta,
    NetClass,
    RuleSet,
    Scope,
    ScopeRef,
    WidthConstraints,
)
from pcb_automation.units import MM_TO_MIL

_DRAFT_NOTE = "Decision-engine draft. Not a production rule until approved."
_OUTER_TOKENS = frozenset({"TOPLAYER", "BOTTOMLAYER"})


class EngineError(ValueError):
    """The design can be read, but a rule cannot be justified."""


@dataclass(frozen=True)
class Decision:
    topic: str
    summary: str
    value: str
    standard: str
    extrapolated: bool = False

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass
class EngineResult:
    ruleset: RuleSet
    decisions: list[Decision] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return {
            "ruleset": self.ruleset.to_dict(),
            "decisions": [item.to_dict() for item in self.decisions],
        }


def evaluate(design: DesignInput) -> EngineResult:
    """Build the draft stackup, classes, and design rules for a request."""
    decisions: list[Decision] = []
    column = _spacing_column(design)
    peaks = [(domain, _peak_volts(domain)) for domain in design.voltages]
    external_widths = [
        (
            load.net_class,
            load.current_a,
            trace_width(
                load.current_a,
                design.temperature_rise_c,
                design.copper_oz,
                internal=False,
            ),
        )
        for load in design.currents
    ]
    wide_power = any(item.width_mm > PLANE_TRACE_WIDTH_MM for _, _, item in external_widths)
    try:
        plan = plan_stackup(design, wide_power_trace=wide_power)
    except StackupError as exc:
        raise EngineError(str(exc)) from exc
    layer_count = plan.stackup.layer_count
    fabrication = _fabrication(design, layer_count)
    if fabrication is not None and layer_count > fabrication.max_layers:
        raise EngineError(
            f"The planned {layer_count} layers exceed the {fabrication.vendor} limit "
            f"({fabrication.max_layers})."
        )
    for reason in plan.reasons:
        decisions.append(
            Decision("stackup", reason, f"{layer_count} layers", "stackup policy")
        )
    decisions.append(
        Decision(
            "stackup",
            plan.inner_copper_source,
            f"{plan.inner_copper_oz:g} oz inner copper",
            "copper weight",
        )
    )
    rules: list[DesignRule] = []
    rules.extend(_clearance_rules(design, peaks, column, fabrication, decisions))
    rules.extend(
        _width_rules(
            design,
            external_widths,
            plan.inner_copper_oz,
            layer_count > 2,
            fabrication,
            decisions,
        )
    )
    net_classes = _net_classes(design)
    diff_classes, diff_rules = _diff_rules(
        design, layer_count, fabrication, decisions
    )
    rules.extend(diff_rules)
    return EngineResult(
        ruleset=RuleSet(
            units=design.units,
            meta=_meta(design),
            stackup=plan.stackup,
            net_classes=net_classes,
            diff_pair_classes=diff_classes,
            layer_classes=_layer_classes(plan.stackup),
            rules=rules,
        ),
        decisions=decisions,
    )


def _spacing_column(design: DesignInput) -> str:
    if design.spacing_profile == "internal":
        return "B1"
    if design.spacing_profile == "polymer_coating":
        return "B4"
    if design.spacing_profile == "conformal_coating":
        return "B5"
    if design.altitude_m > 3050:
        return "B3"
    return "B2"


def _peak_volts(domain: VoltageDomain) -> float:
    if domain.waveform == "ac_rms":
        return domain.volts * math.sqrt(2.0)
    return domain.volts


def _pair_voltage(left: VoltageDomain, right: VoltageDomain) -> float:
    if left.waveform == "dc" and right.waveform == "dc":
        return abs(_peak_volts(left) - _peak_volts(right))
    return max(_peak_volts(left), _peak_volts(right))


def _fabrication(design: DesignInput, layer_count: int) -> FabricationLimits | None:
    fab = design.fabrication
    try:
        return resolve_fabrication(
            manufacturer=design.manufacturer,
            layer_count=layer_count,
            copper_oz=design.copper_oz,
            min_trace_mm=_to_mm(fab.min_trace, design.units) if fab and fab.min_trace else None,
            min_clearance_mm=(
                _to_mm(fab.min_clearance, design.units) if fab and fab.min_clearance else None
            ),
            max_layers=fab.max_layers if fab else None,
        )
    except VendorError as exc:
        raise EngineError(str(exc)) from exc


def _clearance_rules(
    design: DesignInput,
    peaks: list[tuple[VoltageDomain, float]],
    column: str,
    fabrication: FabricationLimits | None,
    decisions: list[Decision],
) -> list[DesignRule]:
    rules: list[DesignRule] = []
    pairs: list[tuple[float, VoltageDomain, VoltageDomain]] = []
    domains = [domain for domain, _ in peaks]
    for index, left in enumerate(domains):
        for right in domains[index + 1 :]:
            pairs.append((_pair_voltage(left, right), left, right))
    pairs.sort(key=lambda item: item[0], reverse=True)
    for voltage, left, right in pairs:
        gap = _floored_gap(voltage, column, fabrication)
        rules.append(
            _clearance_rule(
                f"Clearance_{left.name}_{right.name}",
                ScopeRef.net_class(left.name),
                ScopeRef.net_class(right.name),
                gap,
                design.units,
                f"IPC-2221C {column} {voltage:.0f}V peak",
            )
        )
        decisions.append(
            Decision(
                "clearance",
                f"IPC-2221C {column} functional spacing between {left.name} and {right.name} "
                f"is {_fmt_mm(gap)} mm. This is not an IEC 62368-1 shock-protection distance.",
                _fmt_mm(gap) + " mm",
                f"IPC-2221C Table 6-1 {column}",
            )
        )
    all_gap = _general_gap(peaks, column, fabrication)
    if all_gap is not None:
        rules.append(
            _clearance_rule(
                "Clearance_All",
                ScopeRef.all(),
                ScopeRef.all(),
                all_gap,
                design.units,
                f"IPC-2221C {column} general",
            )
        )
        source = (
            fabrication.source
            if fabrication is not None and not peaks
            else f"IPC-2221C Table 6-1 {column}"
        )
        decisions.append(
            Decision(
                "clearance",
                f"General conductor spacing is {_fmt_mm(all_gap)} mm.",
                _fmt_mm(all_gap) + " mm",
                source,
            )
        )
    elif not rules:
        decisions.append(
            Decision(
                "clearance",
                "No clearance rule was created because no voltage domain or fabrication spacing was given.",
                "none",
                "IPC-2221C Table 6-1",
            )
        )
    return rules


def _general_gap(
    peaks: list[tuple[VoltageDomain, float]],
    column: str,
    fabrication: FabricationLimits | None,
) -> float | None:
    selv = [peak for domain, peak in peaks if domain.kind == "selv"]
    if selv:
        return _floored_gap(max(selv), column, fabrication)
    if peaks:
        return _floored_gap(max(peak for _, peak in peaks), column, fabrication)
    if fabrication is not None:
        return fabrication.min_clearance_mm
    return None


def _floored_gap(
    voltage_peak: float, column: str, fabrication: FabricationLimits | None
) -> float:
    gap = conductor_spacing_mm(voltage_peak, column)
    if fabrication is not None:
        return max(gap, fabrication.min_clearance_mm)
    return gap


def _clearance_rule(
    name: str,
    scope1: ScopeRef,
    scope2: ScopeRef,
    gap_mm: float,
    units: str,
    comment: str,
) -> DesignRule:
    gap = _from_mm(gap_mm, units)
    return DesignRule(
        kind="Clearance",
        name=name,
        comment=comment,
        scope=Scope(net_scope="DifferentNets", scope1=scope1, scope2=scope2),
        constraints=ClearanceConstraints(gap=gap, generic_clearance=gap),
    )


def _width_rules(
    design: DesignInput,
    external_widths: list[tuple[str, float, TraceWidth]],
    inner_oz: float,
    multilayer: bool,
    fabrication: FabricationLimits | None,
    decisions: list[Decision],
) -> list[DesignRule]:
    rules: list[DesignRule] = []
    floor = fabrication.min_trace_mm if fabrication is not None else 0.0
    for name, current, external in external_widths:
        internal = (
            trace_width(current, design.temperature_rise_c, inner_oz, internal=True)
            if multilayer
            else external
        )
        outer = max(external.width_mm, floor)
        inner = max(internal.width_mm, floor)
        rules.append(
            DesignRule(
                kind="Width",
                name=f"Width_{name}",
                comment=f"IPC-2221 {current:.3g}A {design.temperature_rise_c:.0f}C",
                scope=Scope(
                    net_scope="AnyNet",
                    scope1=ScopeRef.net_class(name),
                    scope2=ScopeRef.all(),
                ),
                constraints=_width_constraints(outer, inner, design.units, multilayer),
            )
        )
        extrapolated = external.extrapolated or internal.extrapolated
        reasons = "; ".join(dict.fromkeys(external.extrapolation + internal.extrapolation))
        summary = (
            f"{name}: outer layer {_fmt_mm(outer)} mm, inner layer {_fmt_mm(inner)} mm. "
            f"Temperature rise {design.temperature_rise_c:g} °C."
        )
        if reasons:
            summary = f"{summary} Outside the chart window: {reasons}."
        decisions.append(
            Decision(
                "width",
                summary,
                f"{_fmt_mm(outer)} mm outer",
                "IPC-2221 section 6.2, k=0.048 external / k=0.024 internal, 1.378 mil/oz",
                extrapolated=extrapolated,
            )
        )
    if fabrication is not None:
        floor_width = fabrication.min_trace_mm
        rules.append(
            DesignRule(
                kind="Width",
                name="Width_All",
                comment="Fabrication minimum trace",
                scope=Scope(net_scope="AnyNet", scope1=ScopeRef.all(), scope2=ScopeRef.all()),
                constraints=_width_constraints(floor_width, floor_width, design.units, False),
            )
        )
        decisions.append(
            Decision(
                "width",
                f"General minimum trace is the fabrication minimum, {_fmt_mm(floor_width)} mm.",
                _fmt_mm(floor_width) + " mm",
                fabrication.source,
            )
        )
    elif not rules:
        decisions.append(
            Decision(
                "width",
                "No width rule was created because no current or fabrication trace limit was given.",
                "none",
                "IPC-2221 section 6.2",
            )
        )
    return rules


def _width_constraints(
    outer_mm: float, inner_mm: float, units: str, multilayer: bool
) -> WidthConstraints:
    cap_mm = max(outer_mm, inner_mm, ROUTING_MAX_WIDTH_MM)
    layers: dict[str, LayerWidth] = {}
    for token in LAYER_TOKENS:
        use_inner = multilayer and token not in _OUTER_TOKENS
        width = inner_mm if use_inner else outer_mm
        layers[token] = LayerWidth(
            _from_mm(width, units),
            _from_mm(width, units),
            _from_mm(cap_mm, units),
        )
    return WidthConstraints(
        min_width=_from_mm(outer_mm, units),
        preferred_width=_from_mm(outer_mm, units),
        max_width=_from_mm(cap_mm, units),
        layer_widths=layers,
    )


def _diff_rules(
    design: DesignInput,
    layer_count: int,
    fabrication: FabricationLimits | None,
    decisions: list[Decision],
) -> tuple[list[DiffPairClass], list[DesignRule]]:
    classes: list[DiffPairClass] = []
    rules: list[DesignRule] = []
    if not design.interfaces:
        return classes, rules
    geometry = _geometry(design, layer_count, decisions)
    min_width = fabrication.min_trace_mm if fabrication is not None else None
    min_gap = fabrication.min_clearance_mm if fabrication is not None else None
    for interface in design.interfaces:
        classes.append(DiffPairClass(name=interface.diff_pair_class, pairs=list(interface.pairs)))
        target, source = _diff_target(interface)
        if geometry is None:
            decisions.append(
                Decision(
                    "impedance",
                    f"Class {interface.diff_pair_class} was created. The differential geometry "
                    "was not solved because dielectric height and εr were not given.",
                    f"{target:g} ohm target",
                    source,
                )
            )
            continue
        solved = _solve_interface(geometry, target, min_width, min_gap)
        length_mm = (
            _to_mm(interface.max_uncoupled_length, design.units)
            if interface.max_uncoupled_length is not None
            else DEFAULT_MAX_UNCOUPLED_LENGTH_MM
        )
        length_source = (
            "design input"
            if interface.max_uncoupled_length is not None
            else "500 mil routing budget; not an uncoupled-length limit from the interface standard"
        )
        rules.append(
            DesignRule(
                kind="DiffPairsRouting",
                name=f"Diff_{interface.diff_pair_class}",
                comment=f"IPC-2141 {solved.structure} {target:.0f}ohm",
                scope=Scope(
                    net_scope="AnyNet",
                    scope1=ScopeRef.diff_pair_class(interface.diff_pair_class),
                    scope2=ScopeRef.all(),
                ),
                constraints=DiffPairConstraints(
                    min_gap=_from_mm(solved.gap_mm, design.units),
                    preferred_gap=_from_mm(solved.gap_mm, design.units),
                    max_gap=_from_mm(solved.gap_mm, design.units),
                    min_width=_from_mm(solved.width_mm, design.units),
                    preferred_width=_from_mm(solved.width_mm, design.units),
                    max_width=_from_mm(solved.width_mm, design.units),
                    max_uncoupled_length=_from_mm(length_mm, design.units),
                ),
            )
        )
        error = abs(solved.zdiff_ohm - target) / target * 100.0
        range_text = (
            "Inside the IPC-2141 model range."
            if solved.within_model_range
            else "Outside the IPC-2141 model range; confirm the result with a field solver."
        )
        decisions.append(
            Decision(
                "impedance",
                f"{interface.diff_pair_class}: width {_fmt_mm(solved.width_mm)} mm, "
                f"gap {_fmt_mm(solved.gap_mm)} mm, calculated {solved.zdiff_ohm:.1f} ohm "
                f"(target {target:g} ohm, error {error:.1f}%). {range_text} "
                f"Maximum uncoupled length {_fmt_mm(length_mm)} mm ({length_source}).",
                f"{solved.zdiff_ohm:.1f} ohm",
                source + "; " + geometry.source,
                extrapolated=not solved.within_model_range or error > 10,
            )
        )
    return classes, rules


@dataclass(frozen=True)
class _Geometry:
    structure: str
    er: float
    dielectric_height_mm: float
    plane_spacing_mm: float | None
    thickness_mm: float
    source: str


def _geometry(
    design: DesignInput, layer_count: int, decisions: list[Decision]
) -> _Geometry | None:
    requested = design.impedance
    preset: StackupPreset | None = None
    if requested is not None and requested.preset:
        if requested.preset != "jlcpcb_4l_7628":
            raise EngineError(f"Unknown impedance preset: {requested.preset}")
        if layer_count != 4:
            raise EngineError("jlcpcb_4l_7628 applies only to a 4-layer stackup.")
        preset = default_stackup_preset("JLCPCB", 4)
    elif requested is None or _impedance_blank(requested):
        preset = default_stackup_preset(design.manufacturer, layer_count)
    er = requested.er if requested is not None and requested.er is not None else None
    height = (
        _to_mm(requested.dielectric_height, design.units)
        if requested is not None and requested.dielectric_height is not None
        else None
    )
    plane = (
        _to_mm(requested.plane_spacing, design.units)
        if requested is not None and requested.plane_spacing is not None
        else None
    )
    structure = requested.structure if requested is not None else "microstrip"
    source = "design input"
    if preset is not None:
        er = er if er is not None else preset.er
        height = height if height is not None else preset.dielectric_height_mm
        source = preset.source
    if er is None or (structure == "microstrip" and height is None):
        return None
    if structure == "stripline" and plane is None:
        decisions.append(
            Decision(
                "impedance",
                "Stripline needs the dielectric thickness between the planes (plane_spacing).",
                "not solved",
                "IPC-2141A edge-coupled symmetric stripline",
            )
        )
        return None
    if height is None:
        return None
    return _Geometry(
        structure=structure,
        er=er,
        dielectric_height_mm=height,
        plane_spacing_mm=plane,
        thickness_mm=design.copper_oz * MILS_PER_OZ * MM_PER_MIL,
        source=source,
    )


def _impedance_blank(requested) -> bool:
    return (
        requested.preset is None
        and requested.er is None
        and requested.dielectric_height is None
        and requested.plane_spacing is None
    )


def _diff_target(interface: InterfaceInput) -> tuple[float, str]:
    if interface.target_diff_ohm is not None:
        return interface.target_diff_ohm, "design input"
    if interface.family in INTERFACE_DIFF_OHM:
        return INTERFACE_DIFF_OHM[interface.family], INTERFACE_DIFF_SOURCE[interface.family]
    raise EngineError(
        f"Enter target_diff_ohm for {interface.family}. "
        "DDR and PCIe targets are not in the catalog because they depend on the generation."
    )


def _solve_interface(
    geometry: _Geometry,
    target: float,
    min_width_mm: float | None,
    min_gap_mm: float | None,
) -> DiffPairGeometry:
    if geometry.structure == "microstrip":
        height = geometry.dielectric_height_mm
        return solve_microstrip_diff(
            target,
            height_mm=height,
            thickness_mm=geometry.thickness_mm,
            er=geometry.er,
            min_width_mm=min_width_mm if min_width_mm is not None else MICROSTRIP_WH_RANGE[0] * height,
            min_gap_mm=min_gap_mm if min_gap_mm is not None else 0.1 * height,
        )
    assert geometry.plane_spacing_mm is not None
    return solve_stripline_diff(
        target,
        plane_spacing_mm=geometry.plane_spacing_mm,
        thickness_mm=geometry.thickness_mm,
        er=geometry.er,
        min_width_mm=min_width_mm if min_width_mm is not None else 0.1,
        min_gap_mm=min_gap_mm if min_gap_mm is not None else 0.1,
    )


def _net_classes(design: DesignInput) -> list[NetClass]:
    merged: dict[str, list[str]] = {}
    for domain in design.voltages:
        _add_members(merged, domain.name, domain.nets)
    for load in design.currents:
        _add_members(merged, load.net_class, load.nets)
    return [NetClass(name=name, nets=nets) for name, nets in merged.items()]


def _add_members(merged: dict[str, list[str]], name: str, nets: list[str]) -> None:
    bucket = merged.setdefault(name, [])
    for net in nets:
        if net not in bucket:
            bucket.append(net)


def _layer_classes(stackup) -> list[LayerClass]:
    grouped: dict[str, list[str]] = {}
    for layer in stackup.layers:
        grouped.setdefault(layer.function, []).append(layer.name)
    return [LayerClass(name=f"{function}_Layers", layers=names) for function, names in grouped.items()]


def _meta(design: DesignInput) -> Meta:
    notes = design.notes.strip()
    combined = f"{notes} {_DRAFT_NOTE}".strip() if notes else _DRAFT_NOTE
    return Meta(
        project_name=design.project_name,
        pcb_type=design.pcb_type,
        manufacturer=design.manufacturer,
        notes=combined,
    )


def _to_mm(value: float, units: str) -> float:
    if units == "mm":
        return float(value)
    return float(Decimal(str(value)) / MM_TO_MIL)


def _from_mm(value_mm: float, units: str) -> float:
    if units == "mm":
        return float(value_mm)
    return float(Decimal(str(value_mm)) * MM_TO_MIL)


def _fmt_mm(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")
