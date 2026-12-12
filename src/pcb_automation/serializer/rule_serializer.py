"""Serialize an approved RuleSet into an Altium Designer .RUL file.

Import path in Altium: PCB document, Design > Rules > right-click Design
Rules > Import Rules. Each output line is one rule. Fields are pipe-separated
``KEY=value`` pairs in the order used by Altium's own exporter.
"""

from __future__ import annotations

import secrets
import string
from pathlib import Path
from typing import Callable

from pcb_automation.altium_layers import LAYER_TOKENS, WIDTH_LAYER_TOKENS
from pcb_automation.models.schema import (
    ClearanceConstraints,
    DesignRule,
    DiffPairConstraints,
    LayerWidth,
    RuleSet,
    WidthConstraints,
)
from pcb_automation.units import format_impedance, format_length

_ID_ALPHABET = string.ascii_uppercase
# Altium ends every rule with U+00B6, then CRLF. Without that byte the
# importer reports "Invalid RUL file structure!".
RECORD_MARK = "\u00b6"
_COMMON_FIELDS = (
    "SELECTION",
    "LAYER",
    "LOCKED",
    "POLYGONOUTLINE",
    "USERROUTED",
    "KEEPOUT",
    "UNIONINDEX",
    "RULEKIND",
    "NETSCOPE",
    "LAYERKIND",
    "SCOPE1EXPRESSION",
    "SCOPE2EXPRESSION",
    "NAME",
    "ENABLED",
    "PRIORITY",
    "COMMENT",
    "UNIQUEID",
    "DEFINEDBYLOGICALDOCUMENT",
)


class RuleSerializationError(ValueError):
    """The rule set cannot be written as a valid .RUL document."""


def generate_unique_id() -> str:
    return "".join(secrets.choice(_ID_ALPHABET) for _ in range(8))


class RuleSerializer:
    """Convert the intermediate rule model to Altium .RUL text.

    Priorities are resolved per ``RULEKIND``. When every rule of a kind
    already carries a priority, those approved numbers are kept. When none
    do, priority 1 is given to the most specific scope and the largest
    number to ``All``. Equal specificity keeps the document order.
    """

    def __init__(self, id_factory: Callable[[], str] | None = None) -> None:
        self._id_factory = id_factory or generate_unique_id

    def serialize(self, ruleset: RuleSet) -> str:
        prepared = self._prepare(ruleset)
        used_ids: set[str] = set()
        lines = [
            self._render(rule, priority, ruleset.units, used_ids)
            for rule, priority in prepared
        ]
        if not lines:
            return ""
        return "".join(f"{line}{RECORD_MARK}\r\n" for line in lines)

    def serialize_to_file(self, ruleset: RuleSet, path: str | Path) -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        text = self.serialize(ruleset)
        destination.write_bytes(text.encode("latin-1"))
        return destination

    def _prepare(self, ruleset: RuleSet) -> list[tuple[DesignRule, int]]:
        groups: dict[str, list[tuple[int, DesignRule]]] = {}
        kind_order: list[str] = []
        for index, rule in enumerate(ruleset.rules):
            groups.setdefault(rule.kind, []).append((index, rule))
            if rule.kind not in kind_order:
                kind_order.append(rule.kind)

        prepared: list[tuple[DesignRule, int]] = []
        for kind in kind_order:
            items = groups[kind]
            priorities = [rule.priority for _, rule in items]
            if any(priority is None for priority in priorities) and any(
                priority is not None for priority in priorities
            ):
                raise RuleSerializationError(
                    f"{kind}: set priority on every rule of this kind, or on none"
                )
            if all(priority is None for priority in priorities):
                ranked = sorted(
                    items,
                    key=lambda item: (-item[1].scope.specificity(), item[0]),
                )
                numbered = [(rule, rank) for rank, (_, rule) in enumerate(ranked, start=1)]
            else:
                assigned = [int(priority) for priority in priorities if priority is not None]
                if any(priority < 1 for priority in assigned):
                    raise RuleSerializationError(f"{kind}: priority must be 1 or greater")
                if len(set(assigned)) != len(assigned):
                    raise RuleSerializationError(f"{kind}: duplicate priority")
                numbered = sorted(
                    ((rule, int(rule.priority)) for _, rule in items if rule.priority is not None),
                    key=lambda item: item[1],
                )
            prepared.extend(numbered)
        return prepared

    def _render(
        self,
        rule: DesignRule,
        priority: int,
        units: str,
        used_ids: set[str],
    ) -> str:
        unique_id = self._allocate_id(rule.unique_id, rule.name, used_ids)
        comment = rule.comment.strip() or " "
        fields: list[tuple[str, str]] = [
            ("SELECTION", _bool(rule.flags.selection)),
            ("LAYER", rule.flags.layer),
            ("LOCKED", _bool(rule.flags.locked)),
            ("POLYGONOUTLINE", _bool(rule.flags.polygon_outline)),
            ("USERROUTED", _bool(rule.flags.user_routed)),
            ("KEEPOUT", _bool(rule.flags.keepout)),
            ("UNIONINDEX", str(rule.flags.union_index)),
            ("RULEKIND", rule.kind),
            ("NETSCOPE", rule.scope.net_scope),
            ("LAYERKIND", rule.scope.layer_kind),
            ("SCOPE1EXPRESSION", rule.scope.scope1.to_expression()),
            ("SCOPE2EXPRESSION", rule.scope.scope2.to_expression()),
            ("NAME", rule.name),
            ("ENABLED", _bool(rule.enabled)),
            ("PRIORITY", str(priority)),
            ("COMMENT", comment),
            ("UNIQUEID", unique_id),
            ("DEFINEDBYLOGICALDOCUMENT", _bool(rule.flags.defined_by_logical_document)),
        ]
        fields.extend(_kind_fields(rule, units))
        if [name for name, _ in fields][: len(_COMMON_FIELDS)] != list(_COMMON_FIELDS):
            raise RuleSerializationError("common field order drifted")
        return _join(fields, rule.name)

    def _allocate_id(self, requested: str | None, rule_name: str, used_ids: set[str]) -> str:
        if requested is not None:
            if requested in used_ids:
                raise RuleSerializationError(f"{rule_name}: duplicate UNIQUEID {requested}")
            used_ids.add(requested)
            return requested
        for _ in range(100):
            candidate = self._id_factory()
            if (
                isinstance(candidate, str)
                and len(candidate) == 8
                and candidate.isalpha()
                and candidate.isupper()
                and candidate not in used_ids
            ):
                used_ids.add(candidate)
                return candidate
        raise RuleSerializationError(f"{rule_name}: could not allocate a UNIQUEID")


def _kind_fields(rule: DesignRule, units: str) -> list[tuple[str, str]]:
    constraints = rule.constraints
    if isinstance(constraints, ClearanceConstraints):
        return [
            ("GAP", format_length(constraints.gap, units)),
            ("GENERICCLEARANCE", format_length(constraints.generic_clearance, units)),
            (
                "IGNOREPADTOPADCLEARANCEINFOOTPRINT",
                _bool(constraints.ignore_pad_to_pad_clearance_in_footprint),
            ),
            ("OBJECTCLEARANCES", constraints.object_clearances or " "),
        ]
    if isinstance(constraints, WidthConstraints):
        fields = [
            ("MAXLIMIT", format_length(constraints.max_width, units)),
            ("MINLIMIT", format_length(constraints.min_width, units)),
            ("PREFEREDWIDTH", format_length(constraints.preferred_width, units)),
        ]
        fields.extend(
            _layer_width_fields(
                WIDTH_LAYER_TOKENS,
                units,
                LayerWidth(
                    constraints.min_width,
                    constraints.preferred_width,
                    constraints.max_width,
                ),
                constraints.layer_widths,
            )
        )
        impedance = constraints.impedance
        minimum = impedance.min_ohm if impedance is not None else 50.0
        maximum = impedance.max_ohm if impedance is not None else 50.0
        favorite = impedance.preferred_ohm if impedance is not None else 50.0
        fields.extend(
            [
                ("MINIMP", format_impedance(minimum)),
                ("MAXIMP", format_impedance(maximum)),
                ("FAVIMP", format_impedance(favorite)),
            ]
        )
        return fields
    if isinstance(constraints, DiffPairConstraints):
        fields = [
            ("MAXLIMIT", format_length(constraints.max_gap, units)),
            ("MINLIMIT", format_length(constraints.min_gap, units)),
            ("MOSTFREQGAP", format_length(constraints.preferred_gap, units)),
        ]
        fields.extend(
            _layer_width_fields(
                LAYER_TOKENS,
                units,
                LayerWidth(
                    constraints.min_width,
                    constraints.preferred_width,
                    constraints.max_width,
                ),
                constraints.layer_widths,
            )
        )
        fields.append(
            ("MAXUNCOUPLEDLENGTH", format_length(constraints.max_uncoupled_length, units))
        )
        return fields
    raise RuleSerializationError(f"{rule.name}: unsupported constraints")


def _layer_width_fields(
    tokens: tuple[str, ...],
    units: str,
    default: LayerWidth,
    overrides: dict[str, LayerWidth],
) -> list[tuple[str, str]]:
    fields: list[tuple[str, str]] = []
    for token in tokens:
        chosen = overrides.get(token, default)
        fields.append((f"{token}_MINWIDTH", format_length(chosen.min_width, units)))
        fields.append((f"{token}_MAXWIDTH", format_length(chosen.max_width, units)))
        fields.append((f"{token}_PREFWIDTH", format_length(chosen.preferred_width, units)))
    return fields


def _bool(value: bool) -> str:
    return "TRUE" if value else "FALSE"


def _join(fields: list[tuple[str, str]], rule_name: str) -> str:
    parts: list[str] = []
    for key, value in fields:
        if not key.isascii() or not value.isascii():
            raise RuleSerializationError(f"{rule_name}: .RUL fields must be ASCII")
        if "|" in key or "|" in value or "\n" in value or "\r" in value:
            raise RuleSerializationError(f"{rule_name}: field {key} contains a delimiter")
        parts.append(f"{key}={value}")
    return "|".join(parts)
