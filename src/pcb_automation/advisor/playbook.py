"""Checklist for the stackup the engine already chose.

Items name routing risks. They do not replace IPC-2221 spacing or an
IEC 62368-1 creepage calculation.
"""

from __future__ import annotations

from dataclasses import dataclass

from pcb_automation.engine.design_input import DesignInput
from pcb_automation.engine.engine import EngineResult


@dataclass(frozen=True)
class PlaybookItem:
    topic: str
    title: str
    detail: str


@dataclass(frozen=True)
class Playbook:
    items: tuple[PlaybookItem, ...]

    def markdown(self) -> str:
        lines = ["# Design guide", ""]
        if not self.items:
            lines.append("No routing notes were produced for this design.")
            lines.append("")
            return "\n".join(lines)
        for item in self.items:
            lines.append(f"## {item.title}")
            lines.append("")
            lines.append(item.detail)
            lines.append("")
        return "\n".join(lines)


def build_playbook(design: DesignInput, result: EngineResult) -> Playbook:
    """Build the checklist from the approved stackup and the interfaces on it."""
    items: list[PlaybookItem] = []
    items.extend(_reference_planes(design, result))
    if _has_mains_to_selv(design):
        items.append(
            PlaybookItem(
                "isolation",
                "Mains-to-SELV isolation",
                "The clearance rule is IPC-2221C functional spacing. It is not an "
                "IEC 62368-1 creepage or clearance distance. If the safety case needs "
                "a longer creepage path, add a milled slot and confirm the distance "
                "in the safety standard.",
            )
        )
    for interface in design.interfaces:
        pair_list = ", ".join(interface.pairs) if interface.pairs else interface.diff_pair_class
        items.append(
            PlaybookItem(
                "differential",
                f"Length match {interface.diff_pair_class}",
                f"Match the nets of {pair_list} to the length budget in the {interface.family} "
                "specification. When the pair changes layers, place stitching vias beside "
                "the pair so the return path follows the reference plane.",
            )
        )
    return Playbook(tuple(items))


def _has_mains_to_selv(design: DesignInput) -> bool:
    kinds = {domain.kind for domain in design.voltages}
    return "mains_hv" in kinds and "selv" in kinds


def _reference_planes(design: DesignInput, result: EngineResult) -> list[PlaybookItem]:
    stackup = result.ruleset.stackup
    if stackup is None or not design.interfaces:
        return []
    layers = stackup.layers
    notes: list[PlaybookItem] = []
    for index, layer in enumerate(layers):
        if layer.function != "HighSpeed":
            continue
        references = []
        if index > 0 and layers[index - 1].function == "GND":
            references.append(layers[index - 1].name)
        if index + 1 < len(layers) and layers[index + 1].function == "GND":
            references.append(layers[index + 1].name)
        if not references:
            continue
        plane = " and ".join(references)
        for interface in design.interfaces:
            pair = interface.pairs[0] if interface.pairs else interface.diff_pair_class
            notes.append(
                PlaybookItem(
                    "reference",
                    f"Keep the reference under {pair}",
                    f"When routing {pair} on {layer.name}, do not split the {plane} "
                    "reference plane under the pair.",
                )
            )
    return notes
