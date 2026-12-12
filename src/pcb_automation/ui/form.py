"""Turn the Streamlit form into a design-input document.

The payload uses the same fields as ``schemas/design_input.schema.json``.
List columns that the form edits as comma-separated text are split here.
"""

from __future__ import annotations

import math
from typing import Any

from pcb_automation.engine.design_input import DesignInput
from pcb_automation.engine.policy import KNOWN_FAMILIES

PCB_TYPE_LABELS = {
    "high_speed_digital": "High-speed digital",
    "power_electronics": "Power electronics",
    "rf": "RF",
    "mixed_signal": "Mixed signal",
    "general": "General",
}
SPACING_LABELS = {
    "external_uncoated": "External, uncoated (B2/B3)",
    "polymer_coating": "Solder mask (B4)",
    "conformal_coating": "Conformal coating (B5)",
    "internal": "Internal conductors (B1)",
}
INTERFACE_FAMILIES = tuple(sorted(KNOWN_FAMILIES))


def empty_design() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "units": "mm",
        "project_name": "",
        "pcb_type": "general",
        "temperature_rise_c": 10,
        "altitude_m": 0,
        "spacing_profile": "external_uncoated",
        "copper_oz": 1,
        "voltages": [],
        "currents": [],
        "interfaces": [],
    }


def build_design_payload(
    *,
    project_name: str,
    pcb_type: str,
    units: str,
    manufacturer: str | None,
    temperature_rise_c: float,
    altitude_m: float,
    spacing_profile: str,
    copper_oz: float,
    layer_count: int | None,
    inner_copper_oz: float | None,
    notes: str,
    voltages: list[dict[str, Any]],
    currents: list[dict[str, Any]],
    interfaces: list[dict[str, Any]],
    fabrication: dict[str, Any] | None = None,
    impedance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble a document that ``DesignInput.from_dict`` accepts."""
    payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "units": units,
        "project_name": project_name.strip(),
        "pcb_type": pcb_type,
        "temperature_rise_c": temperature_rise_c,
        "altitude_m": altitude_m,
        "spacing_profile": spacing_profile,
        "copper_oz": copper_oz,
        "voltages": [_voltage(row) for row in voltages if _named(row, "name")],
        "currents": [_current(row) for row in currents if _named(row, "net_class")],
        "interfaces": [
            _interface(row) for row in interfaces if _named(row, "diff_pair_class")
        ],
    }
    if notes.strip():
        payload["notes"] = notes.strip()
    if manufacturer and manufacturer.strip():
        payload["manufacturer"] = manufacturer.strip()
    if layer_count is not None:
        payload["layer_count"] = int(layer_count)
    if inner_copper_oz is not None:
        payload["inner_copper_oz"] = inner_copper_oz
    fabrication_payload = _omit_empty(fabrication)
    if fabrication_payload:
        payload["fabrication"] = fabrication_payload
    impedance_payload = _omit_empty(impedance)
    if impedance_payload:
        payload["impedance"] = impedance_payload
    return payload


def parse_design(payload: dict[str, Any]) -> DesignInput:
    return DesignInput.from_dict(payload)


def _voltage(row: dict[str, Any]) -> dict[str, Any]:
    item = {
        "name": str(row["name"]).strip(),
        "kind": row.get("kind") or "selv",
        "volts": _required_number(row.get("volts"), "volts"),
        "waveform": row.get("waveform") or "dc",
    }
    nets = _split_list(row.get("nets"))
    if nets:
        item["nets"] = nets
    return item


def _current(row: dict[str, Any]) -> dict[str, Any]:
    item = {
        "net_class": str(row["net_class"]).strip(),
        "current_a": _required_number(row.get("current_a"), "current_a"),
    }
    nets = _split_list(row.get("nets"))
    if nets:
        item["nets"] = nets
    return item


def _interface(row: dict[str, Any]) -> dict[str, Any]:
    item: dict[str, Any] = {
        "family": str(row.get("family") or "custom").strip().lower(),
        "diff_pair_class": str(row["diff_pair_class"]).strip(),
    }
    target = _optional_number(row.get("target_diff_ohm"))
    if target is not None:
        item["target_diff_ohm"] = target
    length = _optional_number(row.get("max_uncoupled_length"))
    if length is not None:
        item["max_uncoupled_length"] = length
    pairs = _split_list(row.get("pairs"))
    if pairs:
        item["pairs"] = pairs
    return item


def _named(row: dict[str, Any], key: str) -> bool:
    value = row.get(key)
    return isinstance(value, str) and bool(value.strip())


def _split_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, float) and math.isnan(value):
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [part.strip() for part in str(value).split(",") if part.strip()]


def _required_number(value: Any, label: str) -> float:
    number = _optional_number(value)
    if number is None:
        raise ValueError(f"{label} cannot be empty.")
    return number


def _optional_number(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, bool):
        raise ValueError("A numeric field cannot be a boolean.")
    return float(value)


def _omit_empty(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not payload:
        return {}
    cleaned = {}
    for key, value in payload.items():
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, float) and math.isnan(value):
            continue
        cleaned[key] = value
    return cleaned
