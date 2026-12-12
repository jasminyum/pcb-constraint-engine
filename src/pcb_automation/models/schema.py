"""Intermediate design model shared by the decision engine and the exporters.

Lengths use the document ``units`` (``mm`` or ``mil``). Impedance is ohms.
This module does not calculate trace widths or clearances; it only checks
that an approved document is internally consistent.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from pcb_automation.altium_layers import LAYER_TOKEN_SET
from pcb_automation.units import SUPPORTED_UNITS, to_decimal

SCHEMA_VERSION = "1.0.0"
PCB_TYPES = frozenset(
    {"high_speed_digital", "power_electronics", "rf", "mixed_signal", "general"}
)
LAYER_FUNCTIONS = frozenset({"HighSpeed", "Power", "GND", "Signal"})
RULE_KINDS = frozenset({"Clearance", "Width", "DiffPairsRouting"})
NET_SCOPES = frozenset({"AnyNet", "SameNet", "DifferentNets"})
LAYER_KINDS = frozenset({"SameLayer"})
SCOPE_KINDS = frozenset(
    {
        "all",
        "net",
        "net_class",
        "diff_pair",
        "diff_pair_class",
        "layer_class",
        "expression",
    }
)
_DEFAULT_NET_SCOPE = {
    "Clearance": "DifferentNets",
    "Width": "AnyNet",
    "DiffPairsRouting": "AnyNet",
}
_CLASS_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_NET_NAME_RE = re.compile(r"^[A-Za-z0-9_+\-./]+$")
_UNIQUE_ID_RE = re.compile(r"^[A-Z]{8}$")
_VERSION_RE = re.compile(r"^1\.0\.\d+$")


class SchemaError(ValueError):
    """The intermediate document does not match the Phase 1 schema."""


def _reject_unknown(data: Mapping[str, Any], allowed: set[str], path: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise SchemaError(f"{path}: unknown fields: {', '.join(unknown)}")


def _as_dict(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SchemaError(f"{path} must be an object")
    return value


def _as_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise SchemaError(f"{path} must be an array")
    return value


def _positive_number(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SchemaError(f"{path} must be a number")
    number = to_decimal(value)
    if number <= 0:
        raise SchemaError(f"{path} must be greater than zero")
    return float(number)


def _non_negative_number(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SchemaError(f"{path} must be a number")
    number = to_decimal(value)
    if number < 0:
        raise SchemaError(f"{path} must be zero or greater")
    return float(number)


def _identifier(value: Any, path: str, *, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise SchemaError(f"{path} has an unsupported name: {value!r}")
    return value


def _ordered_triple(min_v: float, pref_v: float, max_v: float, path: str) -> None:
    if not (min_v <= pref_v <= max_v):
        raise SchemaError(f"{path}: expected min <= preferred <= max")


@dataclass
class ScopeRef:
    """One side of an Altium rule scope, stored without the query wrapper."""

    kind: str
    name: str | None = None
    expression: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in SCOPE_KINDS:
            raise SchemaError(f"unsupported scope kind: {self.kind!r}")
        if self.kind == "all":
            self.name = None
            self.expression = None
            return
        if self.kind == "expression":
            if not isinstance(self.expression, str) or not self.expression.strip():
                raise SchemaError("expression scope requires a non-empty expression")
            if "|" in self.expression or "\n" in self.expression or "\r" in self.expression:
                raise SchemaError("expression scope cannot contain '|' or a newline")
            self.expression = self.expression.strip()
            self.name = None
            return
        self.name = _identifier(self.name, "scope name", pattern=_CLASS_NAME_RE)
        self.expression = None

    @staticmethod
    def all() -> ScopeRef:
        return ScopeRef("all")

    @staticmethod
    def net_class(name: str) -> ScopeRef:
        return ScopeRef("net_class", name=name)

    @staticmethod
    def diff_pair_class(name: str) -> ScopeRef:
        return ScopeRef("diff_pair_class", name=name)

    def to_expression(self) -> str:
        if self.kind == "all":
            return "All"
        if self.kind == "net":
            return f"InNet('{self.name}')"
        if self.kind == "net_class":
            return f"InNetClass('{self.name}')"
        if self.kind == "diff_pair":
            return f"InDifferentialPair('{self.name}')"
        if self.kind == "diff_pair_class":
            return f"InDifferentialPairClass('{self.name}')"
        if self.kind == "layer_class":
            return f"InLayerClass('{self.name}')"
        return str(self.expression)

    def specificity(self) -> int:
        return {
            "all": 0,
            "layer_class": 1,
            "expression": 2,
            "net_class": 2,
            "diff_pair_class": 2,
            "net": 3,
            "diff_pair": 3,
        }[self.kind]

    def to_dict(self) -> dict[str, str]:
        if self.kind == "all":
            return {"kind": "all"}
        if self.kind == "expression":
            return {"kind": "expression", "expression": str(self.expression)}
        return {"kind": self.kind, "name": str(self.name)}

    @classmethod
    def from_dict(cls, data: Any, path: str) -> ScopeRef:
        payload = _as_dict(data, path)
        _reject_unknown(payload, {"kind", "name", "expression"}, path)
        if "kind" not in payload:
            raise SchemaError(f"{path}.kind is required")
        return cls(
            kind=payload["kind"],
            name=payload.get("name"),
            expression=payload.get("expression"),
        )


@dataclass
class Scope:
    net_scope: str = "AnyNet"
    layer_kind: str = "SameLayer"
    scope1: ScopeRef = field(default_factory=ScopeRef.all)
    scope2: ScopeRef = field(default_factory=ScopeRef.all)

    def __post_init__(self) -> None:
        if self.net_scope not in NET_SCOPES:
            raise SchemaError(f"unsupported net_scope: {self.net_scope!r}")
        if self.layer_kind not in LAYER_KINDS:
            raise SchemaError(f"unsupported layer_kind: {self.layer_kind!r}")

    def specificity(self) -> int:
        return self.scope1.specificity() + self.scope2.specificity()

    def to_dict(self) -> dict[str, Any]:
        return {
            "net_scope": self.net_scope,
            "layer_kind": self.layer_kind,
            "scope1": self.scope1.to_dict(),
            "scope2": self.scope2.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any, path: str, *, default_net_scope: str) -> Scope:
        payload = _as_dict(data, path)
        _reject_unknown(payload, {"net_scope", "layer_kind", "scope1", "scope2"}, path)
        return cls(
            net_scope=payload.get("net_scope", default_net_scope),
            layer_kind=payload.get("layer_kind", "SameLayer"),
            scope1=ScopeRef.from_dict(payload["scope1"], f"{path}.scope1")
            if "scope1" in payload
            else ScopeRef.all(),
            scope2=ScopeRef.from_dict(payload["scope2"], f"{path}.scope2")
            if "scope2" in payload
            else ScopeRef.all(),
        )


@dataclass
class RuleFlags:
    selection: bool = False
    layer: str = "TOP"
    locked: bool = False
    polygon_outline: bool = False
    user_routed: bool = True
    keepout: bool = False
    union_index: int = 0
    defined_by_logical_document: bool = False

    def __post_init__(self) -> None:
        for name in (
            "selection",
            "locked",
            "polygon_outline",
            "user_routed",
            "keepout",
            "defined_by_logical_document",
        ):
            if not isinstance(getattr(self, name), bool):
                raise SchemaError(f"flags.{name} must be a boolean")
        if not isinstance(self.layer, str) or not self.layer.strip():
            raise SchemaError("flags.layer must be a non-empty string")
        if isinstance(self.union_index, bool) or not isinstance(self.union_index, int):
            raise SchemaError("flags.union_index must be an integer")
        if self.union_index < 0:
            raise SchemaError("flags.union_index must be zero or greater")
        self.layer = self.layer.strip()

    def to_dict(self) -> dict[str, Any]:
        return {
            "selection": self.selection,
            "layer": self.layer,
            "locked": self.locked,
            "polygon_outline": self.polygon_outline,
            "user_routed": self.user_routed,
            "keepout": self.keepout,
            "union_index": self.union_index,
            "defined_by_logical_document": self.defined_by_logical_document,
        }

    @classmethod
    def from_dict(cls, data: Any, path: str) -> RuleFlags:
        payload = _as_dict(data, path)
        _reject_unknown(payload, set(cls().to_dict()), path)
        return cls(**payload)


@dataclass
class LayerWidth:
    min_width: float
    preferred_width: float
    max_width: float

    def __post_init__(self) -> None:
        _ordered_triple(self.min_width, self.preferred_width, self.max_width, "layer width")

    def to_dict(self) -> dict[str, float]:
        return {
            "min_width": self.min_width,
            "preferred_width": self.preferred_width,
            "max_width": self.max_width,
        }

    @classmethod
    def from_dict(cls, data: Any, path: str) -> LayerWidth:
        payload = _as_dict(data, path)
        _reject_unknown(payload, {"min_width", "preferred_width", "max_width"}, path)
        return cls(
            min_width=_positive_number(payload.get("min_width"), f"{path}.min_width"),
            preferred_width=_positive_number(
                payload.get("preferred_width"), f"{path}.preferred_width"
            ),
            max_width=_positive_number(payload.get("max_width"), f"{path}.max_width"),
        )


def _parse_layer_widths(data: Any, path: str) -> dict[str, LayerWidth]:
    if data is None:
        return {}
    payload = _as_dict(data, path)
    unknown = sorted(set(payload) - LAYER_TOKEN_SET)
    if unknown:
        raise SchemaError(f"{path}: unknown layer tokens: {', '.join(unknown)}")
    return {
        token: LayerWidth.from_dict(value, f"{path}.{token}")
        for token, value in payload.items()
    }


@dataclass
class Impedance:
    min_ohm: float
    preferred_ohm: float
    max_ohm: float

    def __post_init__(self) -> None:
        _ordered_triple(self.min_ohm, self.preferred_ohm, self.max_ohm, "impedance")

    def to_dict(self) -> dict[str, float]:
        return {
            "min_ohm": self.min_ohm,
            "preferred_ohm": self.preferred_ohm,
            "max_ohm": self.max_ohm,
        }

    @classmethod
    def from_dict(cls, data: Any, path: str) -> Impedance:
        payload = _as_dict(data, path)
        _reject_unknown(payload, {"min_ohm", "preferred_ohm", "max_ohm"}, path)
        return cls(
            min_ohm=_positive_number(payload.get("min_ohm"), f"{path}.min_ohm"),
            preferred_ohm=_positive_number(
                payload.get("preferred_ohm"), f"{path}.preferred_ohm"
            ),
            max_ohm=_positive_number(payload.get("max_ohm"), f"{path}.max_ohm"),
        )


@dataclass
class ClearanceConstraints:
    gap: float
    generic_clearance: float | None = None
    ignore_pad_to_pad_clearance_in_footprint: bool = False
    object_clearances: str = ""

    def __post_init__(self) -> None:
        self.gap = _positive_number(self.gap, "constraints.gap")
        if self.generic_clearance is None:
            self.generic_clearance = self.gap
        else:
            self.generic_clearance = _positive_number(
                self.generic_clearance, "constraints.generic_clearance"
            )
        if not isinstance(self.ignore_pad_to_pad_clearance_in_footprint, bool):
            raise SchemaError("constraints.ignore_pad_to_pad_clearance_in_footprint must be boolean")
        if not isinstance(self.object_clearances, str):
            raise SchemaError("constraints.object_clearances must be a string")
        if "|" in self.object_clearances or "\n" in self.object_clearances:
            raise SchemaError("constraints.object_clearances cannot contain '|' or a newline")

    def to_dict(self) -> dict[str, Any]:
        return {
            "gap": self.gap,
            "generic_clearance": self.generic_clearance,
            "ignore_pad_to_pad_clearance_in_footprint": (
                self.ignore_pad_to_pad_clearance_in_footprint
            ),
            "object_clearances": self.object_clearances,
        }


@dataclass
class WidthConstraints:
    min_width: float
    preferred_width: float
    max_width: float
    impedance: Impedance | None = None
    layer_widths: dict[str, LayerWidth] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.min_width = _positive_number(self.min_width, "constraints.min_width")
        self.preferred_width = _positive_number(
            self.preferred_width, "constraints.preferred_width"
        )
        self.max_width = _positive_number(self.max_width, "constraints.max_width")
        _ordered_triple(self.min_width, self.preferred_width, self.max_width, "width")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "min_width": self.min_width,
            "preferred_width": self.preferred_width,
            "max_width": self.max_width,
        }
        if self.impedance is not None:
            payload["impedance"] = self.impedance.to_dict()
        if self.layer_widths:
            payload["layer_widths"] = {
                token: item.to_dict() for token, item in self.layer_widths.items()
            }
        return payload


@dataclass
class DiffPairConstraints:
    min_gap: float
    preferred_gap: float
    max_gap: float
    min_width: float
    preferred_width: float
    max_width: float
    max_uncoupled_length: float
    layer_widths: dict[str, LayerWidth] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.min_gap = _positive_number(self.min_gap, "constraints.min_gap")
        self.preferred_gap = _positive_number(
            self.preferred_gap, "constraints.preferred_gap"
        )
        self.max_gap = _positive_number(self.max_gap, "constraints.max_gap")
        self.min_width = _positive_number(self.min_width, "constraints.min_width")
        self.preferred_width = _positive_number(
            self.preferred_width, "constraints.preferred_width"
        )
        self.max_width = _positive_number(self.max_width, "constraints.max_width")
        self.max_uncoupled_length = _non_negative_number(
            self.max_uncoupled_length, "constraints.max_uncoupled_length"
        )
        _ordered_triple(self.min_gap, self.preferred_gap, self.max_gap, "diff pair gap")
        _ordered_triple(
            self.min_width, self.preferred_width, self.max_width, "diff pair width"
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "min_gap": self.min_gap,
            "preferred_gap": self.preferred_gap,
            "max_gap": self.max_gap,
            "min_width": self.min_width,
            "preferred_width": self.preferred_width,
            "max_width": self.max_width,
            "max_uncoupled_length": self.max_uncoupled_length,
        }
        if self.layer_widths:
            payload["layer_widths"] = {
                token: item.to_dict() for token, item in self.layer_widths.items()
            }
        return payload


Constraints = ClearanceConstraints | WidthConstraints | DiffPairConstraints


@dataclass
class DesignRule:
    kind: str
    name: str
    constraints: Constraints
    scope: Scope = field(default_factory=Scope)
    enabled: bool = True
    priority: int | None = None
    comment: str = ""
    unique_id: str | None = None
    flags: RuleFlags = field(default_factory=RuleFlags)

    def __post_init__(self) -> None:
        if self.kind not in RULE_KINDS:
            raise SchemaError(f"unsupported rule kind: {self.kind!r}")
        self.name = _identifier(self.name, "rule name", pattern=_CLASS_NAME_RE)
        if not isinstance(self.enabled, bool):
            raise SchemaError(f"{self.name}: enabled must be a boolean")
        if self.priority is not None:
            if isinstance(self.priority, bool) or not isinstance(self.priority, int):
                raise SchemaError(f"{self.name}: priority must be an integer")
            if self.priority < 1:
                raise SchemaError(f"{self.name}: priority must be 1 or greater")
        if not isinstance(self.comment, str):
            raise SchemaError(f"{self.name}: comment must be a string")
        if "|" in self.comment or "\n" in self.comment or "\r" in self.comment:
            raise SchemaError(f"{self.name}: comment cannot contain '|' or a newline")
        if self.unique_id is not None and _UNIQUE_ID_RE.fullmatch(self.unique_id) is None:
            raise SchemaError(f"{self.name}: unique_id must be 8 uppercase letters")
        expected = {
            "Clearance": ClearanceConstraints,
            "Width": WidthConstraints,
            "DiffPairsRouting": DiffPairConstraints,
        }[self.kind]
        if not isinstance(self.constraints, expected):
            raise SchemaError(f"{self.name}: constraints do not match {self.kind}")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": self.kind,
            "name": self.name,
            "enabled": self.enabled,
            "comment": self.comment,
            "scope": self.scope.to_dict(),
            "constraints": self.constraints.to_dict(),
            "flags": self.flags.to_dict(),
        }
        if self.priority is not None:
            payload["priority"] = self.priority
        if self.unique_id is not None:
            payload["unique_id"] = self.unique_id
        return payload

    @classmethod
    def from_dict(cls, data: Any, path: str) -> DesignRule:
        payload = _as_dict(data, path)
        _reject_unknown(
            payload,
            {
                "kind",
                "name",
                "enabled",
                "priority",
                "comment",
                "unique_id",
                "scope",
                "constraints",
                "flags",
            },
            path,
        )
        kind = payload.get("kind")
        if kind not in RULE_KINDS:
            raise SchemaError(f"{path}.kind is unsupported: {kind!r}")
        name = payload.get("name")
        if not isinstance(name, str):
            raise SchemaError(f"{path}.name is required")
        return cls(
            kind=kind,
            name=name,
            enabled=payload.get("enabled", True),
            priority=payload.get("priority"),
            comment=payload.get("comment", ""),
            unique_id=payload.get("unique_id"),
            scope=Scope.from_dict(
                payload.get("scope", {}),
                f"{path}.scope",
                default_net_scope=_DEFAULT_NET_SCOPE[kind],
            ),
            constraints=_constraints_from_dict(
                kind, payload.get("constraints"), f"{path}.constraints"
            ),
            flags=RuleFlags.from_dict(payload["flags"], f"{path}.flags")
            if "flags" in payload
            else RuleFlags(),
        )


def _constraints_from_dict(kind: str, data: Any, path: str) -> Constraints:
    payload = _as_dict(data, path)
    if kind == "Clearance":
        _reject_unknown(
            payload,
            {
                "gap",
                "generic_clearance",
                "ignore_pad_to_pad_clearance_in_footprint",
                "object_clearances",
            },
            path,
        )
        if "gap" not in payload:
            raise SchemaError(f"{path}.gap is required")
        return ClearanceConstraints(
            gap=payload["gap"],
            generic_clearance=payload.get("generic_clearance"),
            ignore_pad_to_pad_clearance_in_footprint=payload.get(
                "ignore_pad_to_pad_clearance_in_footprint", False
            ),
            object_clearances=payload.get("object_clearances", ""),
        )
    if kind == "Width":
        _reject_unknown(
            payload,
            {"min_width", "preferred_width", "max_width", "impedance", "layer_widths"},
            path,
        )
        impedance = payload.get("impedance")
        return WidthConstraints(
            min_width=payload.get("min_width"),
            preferred_width=payload.get("preferred_width"),
            max_width=payload.get("max_width"),
            impedance=Impedance.from_dict(impedance, f"{path}.impedance")
            if impedance is not None
            else None,
            layer_widths=_parse_layer_widths(payload.get("layer_widths"), f"{path}.layer_widths"),
        )
    _reject_unknown(
        payload,
        {
            "min_gap",
            "preferred_gap",
            "max_gap",
            "min_width",
            "preferred_width",
            "max_width",
            "max_uncoupled_length",
            "layer_widths",
        },
        path,
    )
    return DiffPairConstraints(
        min_gap=payload.get("min_gap"),
        preferred_gap=payload.get("preferred_gap"),
        max_gap=payload.get("max_gap"),
        min_width=payload.get("min_width"),
        preferred_width=payload.get("preferred_width"),
        max_width=payload.get("max_width"),
        max_uncoupled_length=payload.get("max_uncoupled_length"),
        layer_widths=_parse_layer_widths(payload.get("layer_widths"), f"{path}.layer_widths"),
    )


@dataclass
class StackupLayer:
    index: int
    name: str
    function: str
    copper_weight_oz: float | None = None
    thickness: float | None = None

    def __post_init__(self) -> None:
        if isinstance(self.index, bool) or not isinstance(self.index, int) or self.index < 1:
            raise SchemaError("stackup layer index must be an integer starting at 1")
        self.name = _identifier(self.name, "stackup layer name", pattern=_CLASS_NAME_RE)
        if self.function not in LAYER_FUNCTIONS:
            raise SchemaError(f"unsupported layer function: {self.function!r}")
        if self.copper_weight_oz is not None:
            self.copper_weight_oz = _positive_number(
                self.copper_weight_oz, "stackup copper_weight_oz"
            )
        if self.thickness is not None:
            self.thickness = _positive_number(self.thickness, "stackup thickness")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "index": self.index,
            "name": self.name,
            "function": self.function,
        }
        if self.copper_weight_oz is not None:
            payload["copper_weight_oz"] = self.copper_weight_oz
        if self.thickness is not None:
            payload["thickness"] = self.thickness
        return payload

    @classmethod
    def from_dict(cls, data: Any, path: str) -> StackupLayer:
        payload = _as_dict(data, path)
        _reject_unknown(
            payload,
            {"index", "name", "function", "copper_weight_oz", "thickness"},
            path,
        )
        return cls(
            index=payload.get("index"),
            name=payload.get("name"),
            function=payload.get("function"),
            copper_weight_oz=payload.get("copper_weight_oz"),
            thickness=payload.get("thickness"),
        )


@dataclass
class Stackup:
    layer_count: int
    layers: list[StackupLayer]

    def __post_init__(self) -> None:
        if isinstance(self.layer_count, bool) or not isinstance(self.layer_count, int):
            raise SchemaError("stackup.layer_count must be an integer")
        if self.layer_count < 2:
            raise SchemaError("stackup.layer_count must be at least 2")
        if len(self.layers) != self.layer_count:
            raise SchemaError("stackup.layer_count must equal the number of layers")
        indexes = [layer.index for layer in self.layers]
        if indexes != list(range(1, self.layer_count + 1)):
            raise SchemaError("stackup layer indexes must be 1..layer_count in order")

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer_count": self.layer_count,
            "layers": [layer.to_dict() for layer in self.layers],
        }

    @classmethod
    def from_dict(cls, data: Any, path: str) -> Stackup:
        payload = _as_dict(data, path)
        _reject_unknown(payload, {"layer_count", "layers"}, path)
        layers = _as_list(payload.get("layers"), f"{path}.layers")
        return cls(
            layer_count=payload.get("layer_count"),
            layers=[
                StackupLayer.from_dict(item, f"{path}.layers[{index}]")
                for index, item in enumerate(layers)
            ],
        )


@dataclass
class NetClass:
    name: str
    nets: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.name = _identifier(self.name, "net class name", pattern=_CLASS_NAME_RE)
        self.nets = [
            _identifier(net, f"net class {self.name}", pattern=_NET_NAME_RE)
            for net in self.nets
        ]

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "nets": list(self.nets)}


@dataclass
class DiffPairClass:
    name: str
    pairs: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.name = _identifier(self.name, "diff pair class name", pattern=_CLASS_NAME_RE)
        self.pairs = [
            _identifier(pair, f"diff pair class {self.name}", pattern=_CLASS_NAME_RE)
            for pair in self.pairs
        ]

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "pairs": list(self.pairs)}


@dataclass
class LayerClass:
    name: str
    layers: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.name = _identifier(self.name, "layer class name", pattern=_CLASS_NAME_RE)
        self.layers = [
            _identifier(layer, f"layer class {self.name}", pattern=_CLASS_NAME_RE)
            for layer in self.layers
        ]

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "layers": list(self.layers)}


def _named_list_from_dict(data: Any, path: str, factory: type[Any], item_name: str) -> list[Any]:
    items = []
    seen: set[str] = set()
    for index, raw in enumerate(_as_list(data, path)):
        payload = _as_dict(raw, f"{path}[{index}]")
        allowed = {"name", item_name}
        _reject_unknown(payload, allowed, f"{path}[{index}]")
        if "name" not in payload:
            raise SchemaError(f"{path}[{index}].name is required")
        members = payload.get(item_name, [])
        if not isinstance(members, list) or not all(isinstance(item, str) for item in members):
            raise SchemaError(f"{path}[{index}].{item_name} must be an array of strings")
        item = factory(name=payload["name"], **{item_name: members})
        if item.name in seen:
            raise SchemaError(f"{path}: duplicate name {item.name!r}")
        seen.add(item.name)
        items.append(item)
    return items


@dataclass
class Meta:
    project_name: str = ""
    pcb_type: str | None = None
    manufacturer: str | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.project_name, str):
            raise SchemaError("meta.project_name must be a string")
        if self.pcb_type is not None and self.pcb_type not in PCB_TYPES:
            raise SchemaError(f"unsupported pcb_type: {self.pcb_type!r}")
        if self.manufacturer is not None and (
            not isinstance(self.manufacturer, str) or not self.manufacturer.strip()
        ):
            raise SchemaError("meta.manufacturer must be a non-empty string")
        if not isinstance(self.notes, str):
            raise SchemaError("meta.notes must be a string")

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"project_name": self.project_name, "notes": self.notes}
        if self.pcb_type is not None:
            payload["pcb_type"] = self.pcb_type
        if self.manufacturer is not None:
            payload["manufacturer"] = self.manufacturer
        return payload

    @classmethod
    def from_dict(cls, data: Any, path: str) -> Meta:
        payload = _as_dict(data, path)
        _reject_unknown(payload, {"project_name", "pcb_type", "manufacturer", "notes"}, path)
        return cls(
            project_name=payload.get("project_name", ""),
            pcb_type=payload.get("pcb_type"),
            manufacturer=payload.get("manufacturer"),
            notes=payload.get("notes", ""),
        )


@dataclass
class RuleSet:
    """Approved stackup, class lists, and design rules."""

    rules: list[DesignRule] = field(default_factory=list)
    units: str = "mm"
    schema_version: str = SCHEMA_VERSION
    meta: Meta = field(default_factory=Meta)
    stackup: Stackup | None = None
    net_classes: list[NetClass] = field(default_factory=list)
    diff_pair_classes: list[DiffPairClass] = field(default_factory=list)
    layer_classes: list[LayerClass] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.units not in SUPPORTED_UNITS:
            raise SchemaError(f"unsupported units: {self.units!r}")
        if _VERSION_RE.fullmatch(self.schema_version) is None:
            raise SchemaError(
                f"schema_version must be 1.0.x, got {self.schema_version!r}"
            )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "units": self.units,
            "meta": self.meta.to_dict(),
            "net_classes": [item.to_dict() for item in self.net_classes],
            "diff_pair_classes": [item.to_dict() for item in self.diff_pair_classes],
            "layer_classes": [item.to_dict() for item in self.layer_classes],
            "rules": [rule.to_dict() for rule in self.rules],
        }
        if self.stackup is not None:
            payload["stackup"] = self.stackup.to_dict()
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RuleSet:
        payload = _as_dict(data, "ruleset")
        _reject_unknown(
            payload,
            {
                "schema_version",
                "units",
                "meta",
                "stackup",
                "net_classes",
                "diff_pair_classes",
                "layer_classes",
                "rules",
            },
            "ruleset",
        )
        raw_rules = _as_list(payload.get("rules", []), "rules")
        ruleset = cls(
            schema_version=payload.get("schema_version", SCHEMA_VERSION),
            units=payload.get("units", "mm"),
            meta=Meta.from_dict(payload.get("meta", {}), "meta"),
            stackup=Stackup.from_dict(payload["stackup"], "stackup")
            if "stackup" in payload
            else None,
            net_classes=_named_list_from_dict(
                payload.get("net_classes", []), "net_classes", NetClass, "nets"
            ),
            diff_pair_classes=_named_list_from_dict(
                payload.get("diff_pair_classes", []),
                "diff_pair_classes",
                DiffPairClass,
                "pairs",
            ),
            layer_classes=_named_list_from_dict(
                payload.get("layer_classes", []), "layer_classes", LayerClass, "layers"
            ),
            rules=[
                DesignRule.from_dict(item, f"rules[{index}]")
                for index, item in enumerate(raw_rules)
            ],
        )
        return ruleset


def load_ruleset(path: str | Path) -> RuleSet:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    return RuleSet.from_dict(document)


def dump_ruleset(ruleset: RuleSet, path: str | Path) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(ruleset.to_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
