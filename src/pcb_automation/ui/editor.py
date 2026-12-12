"""Apply the editable approval tables back onto a RuleSet.

Streamlit's data editor returns rows. This module owns that conversion so
an edited gap, trace width, net member, or layer function is what
``RuleSerializer`` and ``ClassScriptGenerator`` export.
"""

from __future__ import annotations

import copy
import math
from typing import Any

from pcb_automation.models.schema import LAYER_FUNCTIONS, RuleSet
from pcb_automation.scripting import ClassScriptGenerator
from pcb_automation.serializer import RuleSerializer

_WIDTH_KEYS = ("min_width", "preferred_width", "max_width")
_GAP_KEYS = ("min_gap", "preferred_gap", "max_gap")


class EditorError(ValueError):
    """The edited tables cannot be written back onto the rule set."""


def tables_from_ruleset(ruleset: RuleSet) -> dict[str, list[dict[str, Any]]]:
    """Rows for the stackup, rule, and class editors."""
    return {
        "stackup": _stackup_rows(ruleset),
        "rules": [_rule_row(index, rule) for index, rule in enumerate(ruleset.rules)],
        "net_classes": [
            {"name": item.name, "nets": ", ".join(item.nets)} for item in ruleset.net_classes
        ],
        "diff_pair_classes": [
            {"name": item.name, "pairs": ", ".join(item.pairs)}
            for item in ruleset.diff_pair_classes
        ],
    }


def apply_tables(ruleset: RuleSet, tables: dict[str, list[dict[str, Any]]]) -> RuleSet:
    """Return a validated rule set that includes the edited table values."""
    if ruleset.stackup is None:
        raise EditorError("The document needs a stackup before the stackup table can be applied.")
    data = copy.deepcopy(ruleset.to_dict())
    data["stackup"] = _apply_stackup(data["stackup"], _rows(tables, "stackup"))
    data["layer_classes"] = _layer_classes_from_stackup(data["stackup"]["layers"])
    data["net_classes"] = _apply_named_classes(
        ruleset.net_classes,
        _rows(tables, "net_classes"),
        "nets",
        data["rules"],
        "net_class",
    )
    data["diff_pair_classes"] = _apply_named_classes(
        ruleset.diff_pair_classes,
        _rows(tables, "diff_pair_classes"),
        "pairs",
        data["rules"],
        "diff_pair_class",
    )
    _apply_rules(data["rules"], _rows(tables, "rules"))
    return RuleSet.from_dict(data)


def export_approved(ruleset: RuleSet) -> tuple[str, str]:
    """Serialize the approved document to ``.RUL`` text and DelphiScript text."""
    return (
        RuleSerializer().serialize(ruleset),
        ClassScriptGenerator().generate(ruleset),
    )


def _stackup_rows(ruleset: RuleSet) -> list[dict[str, Any]]:
    if ruleset.stackup is None:
        return []
    return [
        {
            "index": layer.index,
            "name": layer.name,
            "function": layer.function,
            "copper_weight_oz": layer.copper_weight_oz,
        }
        for layer in ruleset.stackup.layers
    ]


def _rule_row(index: int, rule: Any) -> dict[str, Any]:
    constraints = rule.constraints
    row: dict[str, Any] = {
        "index": index,
        "kind": rule.kind,
        "name": rule.name,
        "enabled": rule.enabled,
        "comment": rule.comment,
        "gap": None,
        "min_width": None,
        "preferred_width": None,
        "max_width": None,
        "min_gap": None,
        "preferred_gap": None,
        "max_gap": None,
        "max_uncoupled_length": None,
    }
    if rule.kind == "Clearance":
        row["gap"] = constraints.gap
    elif rule.kind == "Width":
        row["min_width"] = constraints.min_width
        row["preferred_width"] = constraints.preferred_width
        row["max_width"] = constraints.max_width
    else:
        row["min_gap"] = constraints.min_gap
        row["preferred_gap"] = constraints.preferred_gap
        row["max_gap"] = constraints.max_gap
        row["min_width"] = constraints.min_width
        row["preferred_width"] = constraints.preferred_width
        row["max_width"] = constraints.max_width
        row["max_uncoupled_length"] = constraints.max_uncoupled_length
    return row


def _apply_stackup(stackup: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    if len(rows) != len(stackup["layers"]):
        raise EditorError("The number of stackup rows cannot change.")
    original = {int(layer["index"]): layer for layer in stackup["layers"]}
    layers = []
    for position, raw in enumerate(sorted(rows, key=lambda row: int(_plain(row["index"]))), start=1):
        row = {key: _plain(value) for key, value in raw.items()}
        source = original.get(int(row["index"]))
        if source is None:
            raise EditorError(f"Stackup row {row['index']} is not in the document.")
        function = str(row["function"])
        if function not in LAYER_FUNCTIONS:
            raise EditorError(f"Unsupported layer function: {function}")
        layer = {
            "index": position,
            "name": str(row["name"]).strip(),
            "function": function,
        }
        copper = row.get("copper_weight_oz")
        if copper is not None:
            layer["copper_weight_oz"] = float(copper)
        elif "copper_weight_oz" in source:
            layer["copper_weight_oz"] = source["copper_weight_oz"]
        if "thickness" in source:
            layer["thickness"] = source["thickness"]
        layers.append(layer)
    return {"layer_count": len(layers), "layers": layers}


def _layer_classes_from_stackup(layers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[str]] = {}
    for layer in layers:
        grouped.setdefault(layer["function"], []).append(layer["name"])
    return [
        {"name": f"{function}_Layers", "layers": names} for function, names in grouped.items()
    ]


def _apply_named_classes(
    original: list[Any],
    rows: list[dict[str, Any]],
    member_key: str,
    rules: list[dict[str, Any]],
    scope_kind: str,
) -> list[dict[str, Any]]:
    if len(rows) != len(original):
        raise EditorError("The number of class rows cannot change.")
    renamed: dict[str, str] = {}
    classes = []
    seen: set[str] = set()
    for previous, raw in zip(original, rows):
        row = {key: _plain(value) for key, value in raw.items()}
        name = str(row["name"]).strip()
        if name in seen:
            raise EditorError(f"Duplicate class name: {name}")
        seen.add(name)
        if previous.name != name:
            renamed[previous.name] = name
        classes.append({"name": name, member_key: _split_list(row.get(member_key))})
    for rule in rules:
        scope = rule.get("scope") or {}
        for side in ("scope1", "scope2"):
            ref = scope.get(side)
            if isinstance(ref, dict) and ref.get("kind") == scope_kind and ref.get("name") in renamed:
                ref["name"] = renamed[ref["name"]]
    return classes


def _apply_rules(rules: list[dict[str, Any]], rows: list[dict[str, Any]]) -> None:
    if len(rows) != len(rules):
        raise EditorError("The number of rule rows cannot change.")
    by_index = {}
    for raw in rows:
        row = {key: _plain(value) for key, value in raw.items()}
        by_index[int(row["index"])] = row
    if set(by_index) != set(range(len(rules))):
        raise EditorError("Rule rows are missing the index field.")
    for index, rule in enumerate(rules):
        row = by_index[index]
        if str(row["kind"]) != rule["kind"]:
            raise EditorError(f"The kind of rule {rule['name']} cannot change.")
        rule["name"] = str(row["name"]).strip()
        rule["enabled"] = _as_bool(row.get("enabled", True))
        comment = row.get("comment")
        rule["comment"] = "" if comment is None else str(comment)
        _apply_constraints(rule, row)


def _apply_constraints(rule: dict[str, Any], row: dict[str, Any]) -> None:
    constraints = rule["constraints"]
    if rule["kind"] == "Clearance":
        gap = _required_float(row.get("gap"), f"{rule['name']} gap")
        constraints["gap"] = gap
        constraints["generic_clearance"] = gap
        return
    if rule["kind"] == "Width":
        _assign_width(constraints, row, rule["name"])
        return
    _assign_width(constraints, row, rule["name"])
    _assign_fields(constraints, row, _GAP_KEYS, rule["name"])
    length = _required_float(
        row.get("max_uncoupled_length"), f"{rule['name']} uncoupled length"
    )
    constraints["max_uncoupled_length"] = length


def _assign_width(constraints: dict[str, Any], row: dict[str, Any], rule_name: str) -> None:
    _assign_fields(constraints, row, _WIDTH_KEYS, rule_name)
    layers = constraints.get("layer_widths")
    if not isinstance(layers, dict):
        return
    for item in layers.values():
        _repair_width(item)


def _assign_fields(
    constraints: dict[str, Any],
    row: dict[str, Any],
    keys: tuple[str, ...],
    rule_name: str,
) -> None:
    old = {key: constraints[key] for key in keys}
    updated = {key: _required_float(row.get(key), f"{rule_name} {key}") for key in keys}
    constraints.update(updated)
    layers = constraints.get("layer_widths")
    if not isinstance(layers, dict):
        return
    for item in layers.values():
        for key, previous in old.items():
            if key in item and _close(item[key], previous):
                item[key] = updated[key]


def _repair_width(item: dict[str, Any]) -> None:
    if item["preferred_width"] < item["min_width"]:
        item["min_width"] = item["preferred_width"]
    if item["preferred_width"] > item["max_width"]:
        item["max_width"] = item["preferred_width"]


def _rows(tables: dict[str, list[dict[str, Any]]], key: str) -> list[dict[str, Any]]:
    rows = tables.get(key)
    if not isinstance(rows, list):
        raise EditorError(f"Missing table: {key}.")
    return rows


def _split_list(value: Any) -> list[str]:
    if value is None:
        return []
    return [part.strip() for part in str(value).split(",") if part.strip()]


def _required_float(value: Any, label: str) -> float:
    if value is None:
        raise EditorError(f"{label} cannot be empty.")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EditorError(f"{label} must be a number.")
    number = float(value)
    if not math.isfinite(number):
        raise EditorError(f"{label} must be a finite number.")
    return number


def _as_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "evet"}
    return bool(value)


def _plain(value: Any) -> Any:
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            value = value.item()
        except Exception:
            return value
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _close(left: Any, right: Any) -> bool:
    return math.isclose(float(left), float(right), rel_tol=1e-9, abs_tol=1e-9)
