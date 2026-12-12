"""Fabrication limits taken from a manufacturer's published capability table.

Only JLCPCB is shipped. The numbers were read from the JLCPCB rigid-PCB
capability page (https://jlcpcb.com/capabilities) in December 2026:

- 1 oz, 1–2 layer: 0.10 mm track and space
- 1 oz, multilayer: 0.09 mm track and space
- 2 oz, 1–2 layer: 0.16 mm track and space
- 2 oz, multilayer: 0.15 mm track and space
- layer count: 1–32

The 4-layer impedance preset is JLCPCB stackup JLC04161H-7628: one ply of
7628 prepreg, 0.2104 mm, εr 4.4, between the outer copper and the inner plane.
"""

from __future__ import annotations

from dataclasses import dataclass

from pcb_automation.engine.policy import INTERFACE_DIFF_OHM


class VendorError(ValueError):
    """No published fabrication limit covers this request."""


@dataclass(frozen=True)
class FabricationLimits:
    vendor: str
    min_trace_mm: float
    min_clearance_mm: float
    max_layers: int
    source: str


@dataclass(frozen=True)
class StackupPreset:
    name: str
    layer_count: int
    er: float
    dielectric_height_mm: float
    source: str


_JLCPCB_SOURCE = (
    "JLCPCB rigid PCB capabilities, https://jlcpcb.com/capabilities, "
    "trace/space table read December 2026"
)
_JLCPCB_1OZ = {
    2: (0.10, 0.10),
    4: (0.09, 0.09),
}
_JLCPCB_2OZ = {
    2: (0.16, 0.16),
    4: (0.15, 0.15),
}

JLCPCB_4L_7628 = StackupPreset(
    name="jlcpcb_4l_7628",
    layer_count=4,
    er=4.4,
    dielectric_height_mm=0.2104,
    source=(
        "JLCPCB stackup JLC04161H-7628, 7628 prepreg 0.2104 mm, "
        "dielectric constant 4.4"
    ),
)


def jlcpcb_limits(layer_count: int, copper_oz: float) -> FabricationLimits:
    if layer_count < 1:
        raise VendorError("layer count must be at least 1")
    table = _table_for_copper(copper_oz)
    group = 2 if layer_count <= 2 else 4
    trace, space = table[group]
    return FabricationLimits(
        vendor="JLCPCB",
        min_trace_mm=trace,
        min_clearance_mm=space,
        max_layers=32,
        source=_JLCPCB_SOURCE,
    )


def resolve_fabrication(
    *,
    manufacturer: str | None,
    layer_count: int,
    copper_oz: float,
    min_trace_mm: float | None,
    min_clearance_mm: float | None,
    max_layers: int | None,
) -> FabricationLimits | None:
    """Merge an explicit limit with a shipped vendor table.

    An explicit value replaces the matching vendor number. A vendor without
    a shipped table needs all three limits from the design input.
    """
    vendor = (manufacturer or "").strip()
    preset: FabricationLimits | None = None
    if vendor.lower() == "jlcpcb":
        try:
            preset = jlcpcb_limits(layer_count, copper_oz)
        except VendorError:
            if any(value is None for value in (min_trace_mm, min_clearance_mm, max_layers)):
                raise
    elif vendor and any(value is None for value in (min_trace_mm, min_clearance_mm, max_layers)):
        raise VendorError(
            f"No verified process table is shipped for {vendor}. "
            "Enter min_trace, min_clearance, and max_layers."
        )
    explicit = (min_trace_mm, min_clearance_mm, max_layers)
    if preset is None and all(value is None for value in explicit):
        return None
    if preset is None and any(value is None for value in explicit):
        raise VendorError(
            "min_trace, min_clearance, and max_layers must be given together for a fabrication limit."
        )
    assert min_trace_mm is not None or preset is not None
    trace = min_trace_mm if min_trace_mm is not None else preset.min_trace_mm  # type: ignore[union-attr]
    space = (
        min_clearance_mm if min_clearance_mm is not None else preset.min_clearance_mm  # type: ignore[union-attr]
    )
    layers = max_layers if max_layers is not None else preset.max_layers  # type: ignore[union-attr]
    return FabricationLimits(
        vendor=preset.vendor if preset is not None else (vendor or "custom"),
        min_trace_mm=trace,
        min_clearance_mm=space,
        max_layers=layers,
        source=preset.source if preset is not None else "design input",
    )


def default_stackup_preset(manufacturer: str | None, layer_count: int) -> StackupPreset | None:
    if (manufacturer or "").lower() == "jlcpcb" and layer_count == JLCPCB_4L_7628.layer_count:
        return JLCPCB_4L_7628
    return None


def _table_for_copper(copper_oz: float) -> dict[int, tuple[float, float]]:
    if copper_oz == 1:
        return _JLCPCB_1OZ
    if copper_oz == 2:
        return _JLCPCB_2OZ
    raise VendorError(
        "The JLCPCB table does not cover this copper weight. "
        "Choose 1 oz or 2 oz, or enter min_trace and min_clearance."
    )


# Re-exported so vendor examples can mention which interfaces have a target.
PUBLISHED_DIFF_OHM = INTERFACE_DIFF_OHM
