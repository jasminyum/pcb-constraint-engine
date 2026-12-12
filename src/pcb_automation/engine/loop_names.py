"""Name tokens that mark a high di/dt power loop.

The stackup policy reads this module. The loop checklist uses the same tokens.
"""

from __future__ import annotations

import re

from pcb_automation.engine.design_input import DesignInput

_SPLIT = re.compile(r"[^A-Za-z0-9+]+")


def has_power_commutation(design: DesignInput) -> bool:
    labels: list[str] = []
    for voltage in design.voltages:
        labels.append(voltage.name)
        labels.extend(voltage.nets)
    for current in design.currents:
        labels.append(current.net_class)
        labels.extend(current.nets)
    return any("power" in name_roles(label) for label in labels)


def name_roles(name: str) -> set[str]:
    folded = name.upper().replace("-", "_")
    tokens = {part for part in _SPLIT.split(folded) if part}
    roles: set[str] = set()
    if "DC_LINK" in folded or "DCLINK" in folded:
        roles.add("power")
    if "SWITCHING_NODE" in folded or "SWITCHINGNODE" in folded:
        roles.add("power")
    if "BUS+" in folded or "BUS+" in tokens:
        roles.add("power")
    if tokens & {"SW", "SWITCH", "PHASE"} or any(token.startswith("SWITCH") for token in tokens):
        roles.add("power")
    if "PGND" in tokens:
        roles.add("power_return")
    if tokens & {"GATE", "HO", "LO", "DRV"} or any(token.startswith("DRV") for token in tokens):
        roles.add("gate")
    if any(token.startswith("KELVIN") for token in tokens):
        roles.add("gate_return")
    return roles
