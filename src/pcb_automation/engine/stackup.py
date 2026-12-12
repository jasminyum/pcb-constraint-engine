"""Choose an even layer count and classify each copper layer.

The count is a routing architecture, not an IPC formula. A controlled-impedance
interface needs a reference plane, so the board starts at four layers. DDR,
or two high-speed families, adds a routing layer pair. DDR together with
another family, or three families, uses eight layers. A user can raise the
count. A count below the requirement is refused.
"""

from __future__ import annotations

from dataclasses import dataclass

from pcb_automation.engine.design_input import DesignInput
from pcb_automation.engine.loop_names import has_power_commutation
from pcb_automation.models.schema import Stackup, StackupLayer

_COMMUTATION_REASON = (
    "High di/dt power commutation loops require a dedicated adjacent return plane "
    "(Layer 2) for flux cancellation and EMI shielding. Layer count starts at 4."
)

_PLANE_TYPES = frozenset({"high_speed_digital", "rf", "mixed_signal"})


class StackupError(ValueError):
    """The requested layer count conflicts with the board requirements."""


@dataclass(frozen=True)
class LayerPlan:
    stackup: Stackup
    reasons: tuple[str, ...]
    inner_copper_oz: float
    inner_copper_source: str


def plan_stackup(design: DesignInput, *, wide_power_trace: bool) -> LayerPlan:
    families = {item.family for item in design.interfaces}
    required = 2
    reasons: list[str] = []
    if design.pcb_type in _PLANE_TYPES or families:
        required = 4
        reasons.append(
            "High-speed, RF, or mixed-signal boards need a reference plane. "
            "The layer count starts at 4."
        )
    if "ddr" in families or len(families) >= 2:
        required = max(required, 6)
        reasons.append(
            "DDR, or more than one high-speed family, needs an extra routing pair. "
            "The minimum is 6 layers."
        )
    if ("ddr" in families and len(families) >= 2) or len(families) >= 3:
        required = 8
        reasons.append(
            "DDR with a second high-speed family, or three families, needs 8 layers."
        )
    if has_power_commutation(design) and design.layer_count is None and required < 4:
        required = 4
        reasons.append(_COMMUTATION_REASON)
    if wide_power_trace and required >= 4:
        reasons.append(
            "One inner layer is a power plane because the IPC-2221 trace exceeds 2 mm."
        )
    if not reasons:
        reasons.append("A low-speed board without a plane is planned as 2 layers. The bottom layer is GND.")
    count = required
    if design.layer_count is not None:
        if design.layer_count < required:
            raise StackupError(
                f"The requested {design.layer_count} layers are below the "
                f"{required} layers this board requires."
            )
        count = design.layer_count
        reasons.append(f"The layer count was set to {count} by the user.")
    inner_oz, inner_source = _inner_copper(design, count)
    layers = _layers(count, design, families, inner_oz)
    return LayerPlan(
        stackup=Stackup(layer_count=count, layers=layers),
        reasons=tuple(reasons),
        inner_copper_oz=inner_oz,
        inner_copper_source=inner_source,
    )


def _layers(
    count: int,
    design: DesignInput,
    families: set[str],
    inner_oz: float,
) -> list[StackupLayer]:
    outer_oz = design.copper_oz
    high_speed = bool(families) or design.pcb_type in {"high_speed_digital", "rf", "mixed_signal"}
    double_ground = design.pcb_type == "rf" and not design.currents
    if count == 2:
        top_function = "Power" if design.pcb_type == "power_electronics" else "Signal"
        return [
            _layer(1, "Top", top_function, outer_oz),
            _layer(2, "Bottom", "GND", outer_oz),
        ]
    if count == 4:
        top = "HighSpeed" if high_speed else "Signal"
        bottom = "HighSpeed" if high_speed else "Signal"
        inner_power = "GND" if double_ground else "Power"
        return [
            _layer(1, "Top", top, outer_oz),
            _layer(2, "GND", "GND", inner_oz),
            _layer(3, "Inner3", inner_power, inner_oz),
            _layer(4, "Bottom", bottom, outer_oz),
        ]
    if count == 6:
        return [
            _layer(1, "Top", "HighSpeed" if high_speed else "Signal", outer_oz),
            _layer(2, "GND_L2", "GND", inner_oz),
            _layer(3, "Mid1", "HighSpeed" if high_speed else "Signal", inner_oz),
            _layer(4, "Power", "Power", inner_oz),
            _layer(5, "GND_L5", "GND", inner_oz),
            _layer(6, "Bottom", "HighSpeed" if high_speed else "Signal", outer_oz),
        ]
    if count == 8:
        return [
            _layer(1, "Top", "HighSpeed", outer_oz),
            _layer(2, "GND_L2", "GND", inner_oz),
            _layer(3, "Mid1", "HighSpeed", inner_oz),
            _layer(4, "GND_L4", "GND", inner_oz),
            _layer(5, "Power", "Power", inner_oz),
            _layer(6, "Mid2", "HighSpeed", inner_oz),
            _layer(7, "GND_L7", "GND", inner_oz),
            _layer(8, "Bottom", "HighSpeed", outer_oz),
        ]
    return _generic(count, outer_oz, inner_oz)


def _generic(count: int, outer_oz: float, inner_oz: float) -> list[StackupLayer]:
    layers = [_layer(1, "Top", "HighSpeed", outer_oz)]
    signal_toggle = True
    for index in range(2, count):
        if index % 2 == 0:
            layers.append(_layer(index, f"GND_L{index}", "GND", inner_oz))
        elif signal_toggle:
            layers.append(_layer(index, f"Mid{index}", "HighSpeed", inner_oz))
            signal_toggle = False
        else:
            layers.append(_layer(index, f"Power_L{index}", "Power", inner_oz))
            signal_toggle = True
    layers.append(_layer(count, "Bottom", "HighSpeed", outer_oz))
    return layers


def _inner_copper(design: DesignInput, count: int) -> tuple[float, str]:
    if design.inner_copper_oz is not None:
        return design.inner_copper_oz, "Inner-layer copper was taken from the input."
    if (design.manufacturer or "").lower() == "jlcpcb" and count > 2:
        return 0.5, "JLCPCB multilayer inner copper defaults to 0.5 oz."
    return design.copper_oz, "Inner-layer copper matches the outer copper."


def _layer(index: int, name: str, function: str, copper_oz: float) -> StackupLayer:
    return StackupLayer(index=index, name=name, function=function, copper_weight_oz=copper_oz)
