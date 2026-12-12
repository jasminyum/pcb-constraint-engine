"""Design request consumed by the Phase 2 decision engine.

Lengths use ``units``. Voltage is the domain magnitude: DC, or AC RMS when
``waveform`` is ``ac_rms``. The engine converts RMS to peak before reading
IPC-2221 Table 6-1.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_NET = re.compile(r"^[A-Za-z0-9_+\-./]+$")
_VERSION = re.compile(r"^1\.0\.\d+$")
PCB_TYPES = frozenset(
    {"high_speed_digital", "power_electronics", "rf", "mixed_signal", "general"}
)
SPACING_PROFILES = frozenset(
    {"external_uncoated", "polymer_coating", "conformal_coating", "internal"}
)


class DesignInputError(ValueError):
    """The design request does not match the Phase 2 input schema."""


def _reject_unknown(data: Mapping[str, Any], allowed: set[str], path: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise DesignInputError(f"{path}: unknown fields: {', '.join(unknown)}")


def _as_dict(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DesignInputError(f"{path} must be an object")
    return value


def _number(value: Any, path: str, *, minimum: float | None = None, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise DesignInputError(f"{path} must be a number")
    if positive and value <= 0:
        raise DesignInputError(f"{path} must be greater than zero")
    if minimum is not None and value < minimum:
        raise DesignInputError(f"{path} must be {minimum} or greater")
    return float(value)


def _identifier(value: Any, path: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise DesignInputError(f"{path} has an unsupported name: {value!r}")
    return value


def _names(value: Any, path: str, pattern: re.Pattern[str]) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise DesignInputError(f"{path} must be an array of strings")
    names = []
    for item in value:
        if pattern.fullmatch(item) is None:
            raise DesignInputError(f"{path} has an unsupported name: {item!r}")
        names.append(item)
    return names


@dataclass
class VoltageDomain:
    name: str
    kind: str
    volts: float
    waveform: str = "dc"
    nets: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.name = _identifier(self.name, "voltage name")
        if self.kind not in {"mains_hv", "selv"}:
            raise DesignInputError(f"unsupported voltage kind: {self.kind!r}")
        if self.waveform not in {"dc", "ac_rms"}:
            raise DesignInputError(f"unsupported waveform: {self.waveform!r}")
        self.volts = _number(self.volts, f"{self.name}.volts", minimum=0)
        self.nets = _names(self.nets, f"{self.name}.nets", _NET)


@dataclass
class CurrentLoad:
    net_class: str
    current_a: float
    nets: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.net_class = _identifier(self.net_class, "current net class")
        self.current_a = _number(self.current_a, f"{self.net_class}.current_a", positive=True)
        self.nets = _names(self.nets, f"{self.net_class}.nets", _NET)


@dataclass
class InterfaceInput:
    family: str
    diff_pair_class: str
    target_diff_ohm: float | None = None
    max_uncoupled_length: float | None = None
    pairs: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.family, str) or not self.family.strip():
            raise DesignInputError("interface family is required")
        self.family = self.family.strip().lower()
        self.diff_pair_class = _identifier(self.diff_pair_class, "diff pair class")
        if self.target_diff_ohm is not None:
            self.target_diff_ohm = _number(
                self.target_diff_ohm, f"{self.diff_pair_class}.target_diff_ohm", positive=True
            )
        if self.max_uncoupled_length is not None:
            self.max_uncoupled_length = _number(
                self.max_uncoupled_length,
                f"{self.diff_pair_class}.max_uncoupled_length",
                minimum=0,
            )
        self.pairs = _names(self.pairs, f"{self.diff_pair_class}.pairs", _IDENTIFIER)


@dataclass
class FabricationInput:
    min_trace: float | None = None
    min_clearance: float | None = None
    max_layers: int | None = None

    def __post_init__(self) -> None:
        if self.min_trace is not None:
            self.min_trace = _number(self.min_trace, "fabrication.min_trace", positive=True)
        if self.min_clearance is not None:
            self.min_clearance = _number(
                self.min_clearance, "fabrication.min_clearance", positive=True
            )
        if self.max_layers is not None:
            if isinstance(self.max_layers, bool) or not isinstance(self.max_layers, int):
                raise DesignInputError("fabrication.max_layers must be an integer")
            if self.max_layers < 2:
                raise DesignInputError("fabrication.max_layers must be at least 2")


@dataclass
class ImpedanceInput:
    er: float | None = None
    dielectric_height: float | None = None
    plane_spacing: float | None = None
    structure: str = "microstrip"
    preset: str | None = None

    def __post_init__(self) -> None:
        if self.structure not in {"microstrip", "stripline"}:
            raise DesignInputError(f"unsupported impedance structure: {self.structure!r}")
        if self.er is not None:
            self.er = _number(self.er, "impedance.er", positive=True)
            if self.er <= 1:
                raise DesignInputError("impedance.er must be greater than 1")
        if self.dielectric_height is not None:
            self.dielectric_height = _number(
                self.dielectric_height, "impedance.dielectric_height", positive=True
            )
        if self.plane_spacing is not None:
            self.plane_spacing = _number(
                self.plane_spacing, "impedance.plane_spacing", positive=True
            )
        if self.preset is not None and not isinstance(self.preset, str):
            raise DesignInputError("impedance.preset must be a string")


@dataclass
class DesignInput:
    pcb_type: str
    units: str = "mm"
    schema_version: str = "1.0.0"
    project_name: str = ""
    manufacturer: str | None = None
    notes: str = ""
    temperature_rise_c: float = 10
    altitude_m: float = 0
    spacing_profile: str = "external_uncoated"
    copper_oz: float = 1
    inner_copper_oz: float | None = None
    layer_count: int | None = None
    voltages: list[VoltageDomain] = field(default_factory=list)
    currents: list[CurrentLoad] = field(default_factory=list)
    interfaces: list[InterfaceInput] = field(default_factory=list)
    fabrication: FabricationInput | None = None
    impedance: ImpedanceInput | None = None

    def __post_init__(self) -> None:
        if self.pcb_type not in PCB_TYPES:
            raise DesignInputError(f"unsupported pcb_type: {self.pcb_type!r}")
        if self.units not in {"mm", "mil"}:
            raise DesignInputError(f"unsupported units: {self.units!r}")
        if _VERSION.fullmatch(self.schema_version) is None:
            raise DesignInputError("schema_version must be 1.0.x")
        if not isinstance(self.project_name, str) or not isinstance(self.notes, str):
            raise DesignInputError("project_name and notes must be strings")
        if self.manufacturer is not None and (
            not isinstance(self.manufacturer, str) or not self.manufacturer.strip()
        ):
            raise DesignInputError("manufacturer must be a non-empty string")
        self.temperature_rise_c = _number(
            self.temperature_rise_c, "temperature_rise_c", positive=True
        )
        self.altitude_m = _number(self.altitude_m, "altitude_m", minimum=0)
        if self.spacing_profile not in SPACING_PROFILES:
            raise DesignInputError(f"unsupported spacing_profile: {self.spacing_profile!r}")
        self.copper_oz = _number(self.copper_oz, "copper_oz", positive=True)
        if self.inner_copper_oz is not None:
            self.inner_copper_oz = _number(self.inner_copper_oz, "inner_copper_oz", positive=True)
        if self.layer_count is not None:
            if isinstance(self.layer_count, bool) or not isinstance(self.layer_count, int):
                raise DesignInputError("layer_count must be an integer")
            if self.layer_count < 2 or self.layer_count % 2 != 0:
                raise DesignInputError("layer_count must be an even integer of at least 2")
        _unique([item.name for item in self.voltages], "voltage name")
        _unique([item.net_class for item in self.currents], "current net class")
        _unique([item.diff_pair_class for item in self.interfaces], "diff pair class")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DesignInput:
        payload = _as_dict(data, "design")
        _reject_unknown(
            payload,
            {
                "schema_version",
                "units",
                "project_name",
                "pcb_type",
                "manufacturer",
                "notes",
                "temperature_rise_c",
                "altitude_m",
                "spacing_profile",
                "copper_oz",
                "inner_copper_oz",
                "layer_count",
                "voltages",
                "currents",
                "interfaces",
                "fabrication",
                "impedance",
            },
            "design",
        )
        if "pcb_type" not in payload:
            raise DesignInputError("design.pcb_type is required")
        return cls(
            pcb_type=payload["pcb_type"],
            units=payload.get("units", "mm"),
            schema_version=payload.get("schema_version", "1.0.0"),
            project_name=payload.get("project_name", ""),
            manufacturer=payload.get("manufacturer"),
            notes=payload.get("notes", ""),
            temperature_rise_c=payload.get("temperature_rise_c", 10),
            altitude_m=payload.get("altitude_m", 0),
            spacing_profile=payload.get("spacing_profile", "external_uncoated"),
            copper_oz=payload.get("copper_oz", 1),
            inner_copper_oz=payload.get("inner_copper_oz"),
            layer_count=payload.get("layer_count"),
            voltages=[
                _voltage(item, index)
                for index, item in enumerate(payload.get("voltages", []))
            ],
            currents=[
                _current(item, index)
                for index, item in enumerate(payload.get("currents", []))
            ],
            interfaces=[
                _interface(item, index)
                for index, item in enumerate(payload.get("interfaces", []))
            ],
            fabrication=_fabrication(payload["fabrication"]) if "fabrication" in payload else None,
            impedance=_impedance(payload["impedance"]) if "impedance" in payload else None,
        )


def load_design_input(path: str | Path) -> DesignInput:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    return DesignInput.from_dict(document)


def _unique(names: list[str], label: str) -> None:
    seen: set[str] = set()
    for name in names:
        if name in seen:
            raise DesignInputError(f"duplicate {label}: {name}")
        seen.add(name)


def _voltage(data: Any, index: int) -> VoltageDomain:
    payload = _as_dict(data, f"voltages[{index}]")
    _reject_unknown(payload, {"name", "kind", "volts", "waveform", "nets"}, f"voltages[{index}]")
    return VoltageDomain(
        name=payload.get("name"),
        kind=payload.get("kind"),
        volts=payload.get("volts"),
        waveform=payload.get("waveform", "dc"),
        nets=payload.get("nets", []),
    )


def _current(data: Any, index: int) -> CurrentLoad:
    payload = _as_dict(data, f"currents[{index}]")
    _reject_unknown(payload, {"net_class", "current_a", "nets"}, f"currents[{index}]")
    return CurrentLoad(
        net_class=payload.get("net_class"),
        current_a=payload.get("current_a"),
        nets=payload.get("nets", []),
    )


def _interface(data: Any, index: int) -> InterfaceInput:
    payload = _as_dict(data, f"interfaces[{index}]")
    _reject_unknown(
        payload,
        {"family", "diff_pair_class", "target_diff_ohm", "max_uncoupled_length", "pairs"},
        f"interfaces[{index}]",
    )
    return InterfaceInput(
        family=payload.get("family"),
        diff_pair_class=payload.get("diff_pair_class"),
        target_diff_ohm=payload.get("target_diff_ohm"),
        max_uncoupled_length=payload.get("max_uncoupled_length"),
        pairs=payload.get("pairs", []),
    )


def _fabrication(data: Any) -> FabricationInput:
    payload = _as_dict(data, "fabrication")
    _reject_unknown(
        payload, {"min_trace", "min_clearance", "max_layers"}, "fabrication"
    )
    return FabricationInput(
        min_trace=payload.get("min_trace"),
        min_clearance=payload.get("min_clearance"),
        max_layers=payload.get("max_layers"),
    )


def _impedance(data: Any) -> ImpedanceInput:
    payload = _as_dict(data, "impedance")
    _reject_unknown(
        payload,
        {"er", "dielectric_height", "plane_spacing", "structure", "preset"},
        "impedance",
    )
    return ImpedanceInput(
        er=payload.get("er"),
        dielectric_height=payload.get("dielectric_height"),
        plane_spacing=payload.get("plane_spacing"),
        structure=payload.get("structure", "microstrip"),
        preset=payload.get("preset"),
    )
