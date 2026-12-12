"""A schematic cross-section of the calculated copper stack.

Labels sit inside each bar so a narrow cockpit column does not clip them.
"""

from __future__ import annotations

from xml.sax.saxutils import escape

from pcb_automation.engine.vendors import StackupPreset
from pcb_automation.models.schema import Stackup

_COLORS = {
    "HighSpeed": "#1d4e89",
    "Signal": "#4c78a8",
    "GND": "#2e7d32",
    "Power": "#c62828",
}
_WIDTH = 360
_COPPER = 32
_DIELECTRIC = 24


def render_stackup_svg(stackup: Stackup, preset: StackupPreset | None = None) -> str:
    height = stackup_svg_height(stackup)
    y = 8
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="{height}" '
        f'viewBox="0 0 {_WIDTH} {height}" preserveAspectRatio="xMidYMid meet" role="img">'
        f'<rect width="{_WIDTH}" height="{height}" fill="#1e293b"/>'
    ]
    copper = list(stackup.layers)
    known = preset is not None and preset.layer_count == stackup.layer_count
    for index, layer in enumerate(copper):
        color = _COLORS.get(layer.function, "#607d8b")
        ounces = layer.copper_weight_oz if layer.copper_weight_oz is not None else 1
        label = f"{layer.name}  ·  {layer.function}  ·  {ounces:g} oz"
        parts.append(
            f'<rect x="0" y="{y}" width="{_WIDTH}" height="{_COPPER}" fill="{color}"/>'
            f'<text x="12" y="{y + 21}" fill="#e2e8f0" font-size="13" font-family="sans-serif">'
            f"{escape(label)}</text>"
        )
        y += _COPPER
        if index < len(copper) - 1:
            outer = index == 0 or index == len(copper) - 2
            if known and outer:
                dielectric = f"prepreg {preset.dielectric_height_mm:g} mm, Er {preset.er:g}"
            else:
                dielectric = "dielectric not in the published preset"
            parts.append(
                f'<rect x="0" y="{y}" width="{_WIDTH}" height="{_DIELECTRIC}" fill="#efe6d2"/>'
                f'<text x="12" y="{y + 16}" fill="#0f172a" font-size="12" font-family="sans-serif">'
                f"{escape(dielectric)}</text>"
            )
            y += _DIELECTRIC
    parts.append("</svg>")
    return "".join(parts)


def stackup_svg_height(stackup: Stackup) -> int:
    gaps = max(0, stackup.layer_count - 1)
    return 16 + stackup.layer_count * _COPPER + gaps * _DIELECTRIC
