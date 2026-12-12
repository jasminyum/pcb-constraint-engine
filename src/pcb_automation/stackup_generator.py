"""Altium Layer Stack Manager exchange file.

Copper thickness is the nominal 35 µm per ounce. Dielectric height and εr are
written only for the published JLCPCB JLC04161H-7628 outer prepreg. The core
between the inner planes is not in that preset, so those numbers are omitted.
"""

from __future__ import annotations

import xml.etree.ElementTree as ElementTree

from pcb_automation.engine.vendors import StackupPreset
from pcb_automation.models.schema import Stackup

_OZ_MM = 0.035


def render_stackupx(stackup: Stackup, preset: StackupPreset | None = None) -> str:
    """Return a UTF-8 XML document for File » Load Stackup from File."""
    root = ElementTree.Element("LayerStackup", {"Version": "1.0"})
    ElementTree.SubElement(root, "Name").text = "Standard Stackup"
    ElementTree.SubElement(root, "Type").text = "Impedance Calculator"
    layers = ElementTree.SubElement(root, "Layers")
    copper = list(stackup.layers)
    use_preset = preset is not None and preset.layer_count == stackup.layer_count
    for index, layer in enumerate(copper):
        _copper_layer(layers, layer.name, layer.copper_weight_oz, index, len(copper))
        if index < len(copper) - 1:
            outer = index == 0 or index == len(copper) - 2
            _dielectric_layer(layers, index + 1, preset if use_preset and outer else None)
    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


def _copper_layer(parent, name: str, ounces: float | None, index: int, count: int) -> None:
    if index == 0:
        placement = "BodyUp"
    elif index == count - 1:
        placement = "BodyDown"
    else:
        placement = "None"
    weight = 1.0 if ounces is None else ounces
    layer = ElementTree.SubElement(
        parent,
        "Layer",
        {"Name": _altium_copper_name(name, index, count), "LayerType": "Signal", "ComponentPlacement": placement},
    )
    ElementTree.SubElement(layer, "CopperWeight").text = _ounces(weight)
    ElementTree.SubElement(layer, "CopperFoil").text = "ED"
    ElementTree.SubElement(layer, "Thickness").text = _thickness(weight)
    ElementTree.SubElement(layer, "ThicknessBasis").text = "Nominal 35 µm per ounce."


def _dielectric_layer(parent, number: int, preset: StackupPreset | None) -> None:
    kind = "Prepreg" if preset is not None else "Core"
    layer = ElementTree.SubElement(
        parent,
        "Layer",
        {"Name": f"Dielectric {number}", "LayerType": kind, "Known": "true" if preset else "false"},
    )
    if preset is None:
        ElementTree.SubElement(layer, "Source").text = (
            "Dielectric height and dielectric constant are not in the published preset."
        )
        return
    ElementTree.SubElement(layer, "Construction").text = "7628"
    ElementTree.SubElement(layer, "DielectricConstant").text = f"{preset.er}"
    ElementTree.SubElement(layer, "Thickness").text = f"{preset.dielectric_height_mm}mm"
    ElementTree.SubElement(layer, "Source").text = preset.source


def _altium_copper_name(name: str, index: int, count: int) -> str:
    if index == 0:
        return "Top Layer"
    if index == count - 1:
        return "Bottom Layer"
    return f"Inner Layer {index}"


def _ounces(weight: float) -> str:
    text = f"{weight:.3f}".rstrip("0").rstrip(".")
    return f"{text}oz"


def _thickness(weight: float) -> str:
    text = f"{weight * _OZ_MM:.4f}".rstrip("0").rstrip(".")
    return f"{text}mm"
