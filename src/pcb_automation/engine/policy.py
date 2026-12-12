"""Routing choices that are not taken from IPC-2221 or IPC-2141.

Each constant is an engine policy. Decision records name it so a reviewer
can change it before approving the rule set.
"""

from __future__ import annotations

# An IPC-2221 trace wider than this is given an inner power plane when the
# board already needs four or more layers for signals. A two-layer power
# board keeps the wide trace instead of being forced to four layers.
PLANE_TRACE_WIDTH_MM = 2.0

# Upper bound of a width rule so a trace wider than the IPC minimum does
# not become a DRC error. It is not a current-capacity limit.
ROUTING_MAX_WIDTH_MM = 10.0

# Used when the interface specification's uncoupled-length limit is absent.
# 12.7 mm is 500 mil, a conventional Altium routing budget.
DEFAULT_MAX_UNCOUPLED_LENGTH_MM = 12.7

# Published differential targets. DDR and PCIe are intentionally absent:
# their targets depend on the generation and the document in force.
INTERFACE_DIFF_OHM = {
    "usb2": 90.0,
    "usb3": 90.0,
    "ethernet": 100.0,
    "hdmi": 100.0,
    "lvds": 100.0,
}
INTERFACE_DIFF_SOURCE = {
    "usb2": "USB 2.0 differential characteristic impedance, 90 ohm nominal",
    "usb3": "USB 3.2 differential characteristic impedance, 90 ohm nominal",
    "ethernet": "IEEE 802.3 twisted-pair differential impedance, 100 ohm nominal",
    "hdmi": "HDMI differential characteristic impedance, 100 ohm nominal",
    "lvds": "TIA/EIA-644 LVDS differential media, 100 ohm nominal",
}
FAMILIES_REQUIRING_TARGET = frozenset({"ddr", "pcie", "custom"})
KNOWN_FAMILIES = frozenset(INTERFACE_DIFF_OHM) | FAMILIES_REQUIRING_TARGET
