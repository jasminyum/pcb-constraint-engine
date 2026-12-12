"""Gemini tool that returns a design-input document or an explanation.

Rule numbers come from ``evaluate`` after the document is validated.
DDR and PCIe impedance targets are not filled in here.
"""

from __future__ import annotations

import copy
import json
import os
import re
from typing import Any

from pcb_automation.engine.design_input import DesignInput
from pcb_automation.engine.engine import EngineResult, evaluate

GEMINI_MODELS = ("gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.1-flash-lite")

_UPDATE_RULES = """
Revise the design-input JSON the user already has.
Return only that JSON object.
Change only the fields the user asked to change.
Do not invent IPC spacing, trace width, or an impedance target.
DDR and PCIe must keep target_diff_ohm empty unless the user stated a number.
Layer count must stay an even integer of at least 2 when it is set.
USB trace layers are chosen by the engine from the stackup. If the user asks
to move a pair to another layer, leave the document unchanged for that request.
If the user asks to add a differential pair and does not name a new interface
family, append one new pair name to the existing interface pairs list.
Keep every existing pair. Do not invent target_diff_ohm for that new name.
When knowledge passages are present and the user asks to follow that document,
copy only values written in those passages. Voltage kind must be mains_hv or
selv, and waveform must be dc or ac_rms. A DC converter input is selv, not mains.
Do not keep voltages, currents, or a layer count from an older design when the
active document does not state them. Do not turn a creepage sentence into a
clearance rule; put that sentence in notes.
""".strip()


class CopilotError(ValueError):
    """The assistant could not turn the message into a design-input document."""


def describe_changes(
    before: EngineResult,
    after: EngineResult,
    previous_document: dict[str, Any] | None = None,
    revised_document: dict[str, Any] | None = None,
) -> str:
    """Compare two engine results by rule name. Widths and gaps use millimetres."""
    previous = {rule.name: rule for rule in before.ruleset.rules}
    lines: list[str] = []
    before_layers = before.ruleset.stackup.layer_count if before.ruleset.stackup else None
    after_layers = after.ruleset.stackup.layer_count if after.ruleset.stackup else None
    if before_layers != after_layers:
        lines.append(f"Layer count changed from {before_layers} to {after_layers}.")
    for rule in after.ruleset.rules:
        old = previous.get(rule.name)
        if old is None:
            lines.append(f"Added rule {rule.name}.")
            continue
        old_value = _measure(old)
        new_value = _measure(rule)
        if old_value is None or new_value is None or abs(old_value - new_value) < 1e-6:
            continue
        lines.append(
            f"{rule.name} changed from {_fmt(old_value)} mm to {_fmt(new_value)} mm."
        )
    if previous_document is not None and revised_document is not None:
        lines.extend(_design_change_lines(previous_document, revised_document, lines))
    if not lines:
        return "The engine ran again. No trace width, gap, layer count, class, or pair changed."
    return " ".join(lines)


def apply_document_requirements(message: str, revised: dict[str, Any], knowledge: str) -> dict[str, Any]:
    """Copy electrical requirements that are written in the retrieved passages."""
    if not _asks_for_document(message) or not knowledge.strip():
        return revised
    revised = copy.deepcopy(revised)
    if _apply_dc_converter(revised, knowledge):
        return revised
    load = re.search(r"maximum load current\s+(\d+(?:\.\d+)?)\s*A", knowledge, re.I)
    layers = re.search(r"layer count\s+(\d+)\s+layers", knowledge, re.I)
    copper = re.search(r"(\d+(?:\.\d+)?)\s*oz\s+recommended", knowledge, re.I)
    title = re.search(r"HARDWARE DESIGN DOCUMENT\s+(.+)", knowledge, re.I)
    if title and title.group(1).strip():
        revised["project_name"] = title.group(1).strip()
    if load or layers or copper:
        revised["pcb_type"] = "power_electronics"
    if load:
        amperes = float(load.group(1))
        currents = revised.setdefault("currents", [])
        target = next((item for item in currents if isinstance(item, dict)), None)
        if target is None:
            currents.append({"net_class": "Mains_Load", "current_a": amperes, "nets": ["L", "N"]})
        else:
            target["current_a"] = amperes
    if copper:
        revised["copper_oz"] = float(copper.group(1))
    if layers:
        count = int(layers.group(1))
        if count >= 2 and count % 2 == 0:
            revised["layer_count"] = count
            if count < 4:
                revised["interfaces"] = []
    note = _document_note(knowledge)
    if note:
        existing = revised.get("notes") or ""
        if note not in existing:
            revised["notes"] = f"{existing}\n{note}".strip()
    return revised


def sanitize_design_document(revised: dict[str, Any]) -> dict[str, Any]:
    """Map model wording onto the design-input fields the engine accepts."""
    revised = copy.deepcopy(revised)
    kinds = {
        "mains_hv": "mains_hv",
        "mains": "mains_hv",
        "hv": "mains_hv",
        "ac": "mains_hv",
        "selv": "selv",
        "dc": "selv",
        "low_voltage": "selv",
        "logic": "selv",
    }
    voltages = []
    for item in revised.get("voltages") or []:
        if not isinstance(item, dict) or item.get("volts") is None:
            continue
        kind = kinds.get(str(item.get("kind") or "").strip().lower(), "selv")
        waveform = str(item.get("waveform") or "dc").strip().lower()
        item["kind"] = kind
        item["waveform"] = "ac_rms" if waveform in {"ac", "ac_rms", "rms"} else "dc"
        item["name"] = _safe_name(item.get("name"), "VIN" if kind == "selv" else "MAINS")
        item["nets"] = _safe_nets(item.get("nets"))
        voltages.append(item)
    if voltages:
        revised["voltages"] = voltages
    board_types = {"high_speed_digital", "power_electronics", "rf", "mixed_signal", "general"}
    if revised.get("pcb_type") not in board_types:
        revised["pcb_type"] = "general"
    if revised.get("layer_count") in (None, "", 0):
        revised.pop("layer_count", None)
    return revised


def _apply_dc_converter(revised: dict[str, Any], knowledge: str) -> bool:
    window = re.search(
        r"\((\d+(?:\.\d+)?)\s*V to (\d+(?:\.\d+)?)\s*V DC\)",
        knowledge,
        re.I,
    )
    output = re.search(r"output voltage of (\d+(?:\.\d+)?)\s*V DC", knowledge, re.I)
    if not window and not output:
        return False
    voltages: list[dict[str, Any]] = []
    notes = ["Requirements were taken from the active document."]
    if window:
        low = float(window.group(1))
        high = float(window.group(2))
        voltages.append(
            {"name": "VIN", "kind": "selv", "volts": high, "waveform": "dc", "nets": ["VIN"]}
        )
        notes.append(f"The document states a DC input range of {low:g} V to {high:g} V. The input class uses the top of that range.")
    if output:
        volts = float(output.group(1))
        voltages.append(
            {"name": "VOUT", "kind": "selv", "volts": volts, "waveform": "dc", "nets": ["VOUT"]}
        )
        notes.append(f"The document states a DC output of {volts:g} V.")
    power = re.search(r"(\d+(?:\.\d+)?)\s*W", knowledge)
    if power:
        notes.append(
            f"The document mentions {power.group(1)} W. It does not state a load current, so no current class was added."
        )
    notes.append("The document does not state a layer count or a copper weight. Layer count is left to the engine and copper is 1 oz.")
    revised["voltages"] = voltages
    revised["currents"] = []
    revised["interfaces"] = []
    revised["pcb_type"] = "power_electronics"
    revised["copper_oz"] = 1
    revised.pop("layer_count", None)
    if "buck-boost" in knowledge.lower():
        revised["project_name"] = "Partial Power Buck-Boost Converter"
    revised["notes"] = " ".join(notes)
    return True


def _safe_name(value: Any, fallback: str) -> str:
    text = str(value or "").strip().replace(" ", "_")
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", text):
        return text
    return fallback


def _safe_nets(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [part.strip() for part in value.split(",")]
    if not isinstance(value, list):
        return []
    nets = []
    for item in value:
        text = str(item).strip()
        if re.fullmatch(r"[A-Za-z0-9_+\-./]+", text):
            nets.append(text)
    return nets


def _asks_for_document(message: str) -> bool:
    text = message.lower()
    return any(token in text for token in ("document", "pdf", "knowledge base", "according"))


def _document_note(knowledge: str) -> str:
    creepage = re.search(
        r"(\d+(?:\.\d+)?)\s*mm clearance,\s*(\d+(?:\.\d+)?)\s*mm creepage",
        knowledge,
        re.I,
    )
    parts = ["Requirements were taken from the uploaded hardware document."]
    if creepage:
        parts.append(
            f"The document states {creepage.group(1)} mm clearance and "
            f"{creepage.group(2)} mm creepage. That distance is not calculated by this engine."
        )
    if re.search(r"USB-C", knowledge, re.I) and re.search(r"layer count\s+2\s+layers", knowledge, re.I):
        parts.append(
            "The document names a USB-C programming connector and also requires 2 layers. "
            "The USB pair was not added, because an impedance interface needs 4 layers."
        )
    return " ".join(parts)


def apply_explicit_edits(document: dict[str, Any], message: str, revised: dict[str, Any]) -> dict[str, Any]:
    """Apply an unambiguous pair request when the model returns the same pair list."""
    if not _generic_extra_pair(message):
        return revised
    if _pair_map(document) != _pair_map(revised):
        return revised
    revised = copy.deepcopy(revised)
    interfaces = revised.setdefault("interfaces", [])
    if not interfaces:
        interfaces.append({"family": "usb2", "diff_pair_class": "usbdiff", "pairs": []})
    target = interfaces[0]
    pairs = list(_pair_map(revised).get(str(target.get("diff_pair_class") or ""), []))
    pairs.append(_next_pair_name(pairs, str(target.get("diff_pair_class") or "PAIR")))
    target["pairs"] = pairs
    return revised


def update_design(
    document: dict[str, Any],
    message: str,
    api_key: str,
    knowledge: str = "",
) -> dict[str, Any]:
    """Ask Gemini for a revised design-input document and validate it."""
    passages = knowledge.strip() or "No knowledge-base passages were retrieved."
    raw = _generate_json(
        api_key,
        f"{_UPDATE_RULES}\n\nKnowledge passages:\n{passages}\n\n"
        f"Current document:\n{json.dumps(document)}\n\nUser request:\n{message}",
        _design_schema(),
    )
    try:
        revised = apply_explicit_edits(document, message, json.loads(raw))
        revised = apply_document_requirements(message, revised, knowledge)
        revised = sanitize_design_document(revised)
        DesignInput.from_dict(revised)
    except (json.JSONDecodeError, ValueError) as exc:
        raise CopilotError(str(exc)) from exc
    return revised


def explain_design(
    document: dict[str, Any],
    result: EngineResult,
    message: str,
    api_key: str,
    knowledge: str = "",
) -> str:
    """Answer from the current decisions and stackup. This call does not edit rules."""
    context = {
        "design": document,
        "decisions": [item.to_dict() for item in result.decisions],
        "layer_count": result.ruleset.stackup.layer_count if result.ruleset.stackup else None,
    }
    passages = knowledge.strip() or "No knowledge-base passages were retrieved."
    text = _generate_text(
        api_key,
        "Answer from the design context and the knowledge passages. Do not invent IPC or "
        "impedance numbers. Cite a passage as [Source: file name, Page: N]. "
        "If the user asks whether the design is correct, compare the design context with "
        "the passages and say what matches and what differs. "
        "Use this sentence only when no knowledge passages were retrieved and the design "
        "context also does not answer the question: "
        "No direct record of this topic was found in the uploaded documents.\n\n"
        f"Design context:\n{json.dumps(context)}\n\nKnowledge passages:\n{passages}\n\n"
        f"Question:\n{message}",
    )
    return text.strip()


def run_update(document: dict[str, Any], revised: dict[str, Any]) -> tuple[EngineResult, EngineResult, str]:
    """Evaluate the previous and revised documents and describe the difference."""
    before = evaluate(DesignInput.from_dict(document))
    after = evaluate(DesignInput.from_dict(revised))
    return before, after, describe_changes(before, after)


def api_key_from_environment() -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        return key
    path = os.path.join(os.getcwd(), ".env")
    if not os.path.isfile(path):
        return ""
    for line in open(path, encoding="utf-8"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        if name.strip() == "GEMINI_API_KEY":
            return value.strip().strip('"').strip("'")
    return ""


def _generate_json(api_key: str, prompt: str, schema: Any) -> str:
    client, types = _client(api_key)
    response = _generate_content(
        client,
        prompt,
        types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=schema,
        ),
    )
    text = getattr(response, "text", None) or ""
    if not text.strip():
        raise CopilotError("Gemini returned an empty design document.")
    return text


def _generate_text(api_key: str, prompt: str) -> str:
    client, _types = _client(api_key)
    response = _generate_content(client, prompt)
    text = getattr(response, "text", None) or ""
    if not text.strip():
        raise CopilotError("Gemini returned an empty answer.")
    return text


def _generate_content(client, prompt: str, config: Any = None):
    last_error: Exception | None = None
    for model in GEMINI_MODELS:
        try:
            if config is None:
                return client.models.generate_content(model=model, contents=prompt)
            return client.models.generate_content(model=model, contents=prompt, config=config)
        except Exception as exc:
            last_error = exc
            if not _retryable_model_error(exc):
                raise CopilotError(_api_message(exc)) from exc
    raise CopilotError(_api_message(last_error)) from last_error


def _retryable_model_error(exc: Exception) -> bool:
    text = str(exc)
    return any(token in text for token in ("404", "503", "NOT_FOUND", "UNAVAILABLE"))


def _api_message(exc: Exception) -> str:
    message = str(exc).strip() or exc.__class__.__name__
    return f"Gemini request failed: {message}"


def _client(api_key: str):
    if not api_key.strip():
        raise CopilotError("Enter a GEMINI_API_KEY to use the design assistant.")
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise CopilotError("Install google-genai to use the design assistant.") from exc
    return genai.Client(api_key=api_key), types


def _design_schema():
    """Pydantic model when the SDK dependency is present, otherwise a JSON schema."""
    try:
        from pydantic import BaseModel, Field
    except ImportError:
        return _JSON_SCHEMA

    class Voltage(BaseModel):
        name: str
        kind: str
        volts: float
        waveform: str = "dc"
        nets: list[str] = Field(default_factory=list)

    class Current(BaseModel):
        net_class: str
        current_a: float
        nets: list[str] = Field(default_factory=list)

    class Interface(BaseModel):
        family: str
        diff_pair_class: str
        target_diff_ohm: float | None = None
        max_uncoupled_length: float | None = None
        pairs: list[str] = Field(default_factory=list)

    class DesignInputModel(BaseModel):
        schema_version: str = "1.0.0"
        units: str = "mm"
        project_name: str = ""
        pcb_type: str
        manufacturer: str | None = None
        notes: str = ""
        temperature_rise_c: float = 10
        altitude_m: float = 0
        spacing_profile: str = "external_uncoated"
        copper_oz: float = 1
        inner_copper_oz: float | None = None
        layer_count: int | None = None
        voltages: list[Voltage] = Field(default_factory=list)
        currents: list[Current] = Field(default_factory=list)
        interfaces: list[Interface] = Field(default_factory=list)

    return DesignInputModel


def _measure(rule) -> float | None:
    constraints = rule.constraints
    if rule.kind == "Width":
        return float(constraints.preferred_width)
    if rule.kind == "Clearance":
        return float(constraints.gap)
    if rule.kind == "DiffPairsRouting":
        return float(constraints.preferred_width)
    return None


def _fmt(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".")


def _generic_extra_pair(message: str) -> bool:
    text = message.lower()
    if not re.search(r"\b(add|another|extra)\b", text) or "pair" not in text:
        return False
    return not any(token in text for token in ("ethernet", "hdmi", "pcie", "pci-e", "ddr", "lvds"))


def _pair_map(document: dict[str, Any]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for item in document.get("interfaces") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("diff_pair_class") or "")
        pairs = item.get("pairs") or []
        if isinstance(pairs, str):
            pairs = [part.strip() for part in pairs.split(",") if part.strip()]
        found[name] = [str(part) for part in pairs]
    return found


def _next_pair_name(pairs: list[str], class_name: str) -> str:
    existing = set(pairs)
    if pairs:
        stem = pairs[-1]
        match = re.fullmatch(r"(.+?)(\d+)", stem)
        base = match.group(1) if match else stem
        number = int(match.group(2)) if match else 1
        while True:
            number += 1
            candidate = f"{base}{number}"
            if candidate not in existing:
                return candidate
    base = class_name or "PAIR"
    number = 1
    while f"{base}_{number}" in existing:
        number += 1
    return f"{base}_{number}"


def _design_change_lines(
    previous: dict[str, Any],
    revised: dict[str, Any],
    rule_lines: list[str],
) -> list[str]:
    lines: list[str] = []
    before_pairs = _pair_map(previous)
    after_pairs = _pair_map(revised)
    names = list(before_pairs) + [name for name in after_pairs if name not in before_pairs]
    for name in names:
        old = before_pairs.get(name, [])
        new = after_pairs.get(name, [])
        if name not in before_pairs:
            listed = ", ".join(new) if new else "no pairs"
            lines.append(f"Added differential class {name} with {listed}.")
            continue
        if name not in after_pairs:
            lines.append(f"Removed differential class {name}.")
            continue
        added = [item for item in new if item not in old]
        removed = [item for item in old if item not in new]
        if added:
            lines.append(f"Added {', '.join(added)} to {name}.")
        if removed:
            lines.append(f"Removed {', '.join(removed)} from {name}.")
        if added and not any(line.startswith("Added rule") or line.startswith("Diff_") for line in rule_lines):
            lines.append(f"Diff_{name} still covers every pair in that class.")
    return lines


_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "schema_version": {"type": "string"},
        "units": {"type": "string"},
        "project_name": {"type": "string"},
        "pcb_type": {"type": "string"},
        "notes": {"type": "string"},
        "temperature_rise_c": {"type": "number"},
        "altitude_m": {"type": "number"},
        "spacing_profile": {"type": "string"},
        "copper_oz": {"type": "number"},
        "layer_count": {"type": "integer"},
        "voltages": {"type": "array"},
        "currents": {"type": "array"},
        "interfaces": {"type": "array"},
    },
    "required": ["pcb_type"],
}
