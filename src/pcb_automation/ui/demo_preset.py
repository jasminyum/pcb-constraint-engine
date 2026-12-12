"""One-click meeting demo. Currents are the stated bus currents, not 3 kW / V."""

from __future__ import annotations

from typing import Any


def half_bridge_demo() -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "units": "mm",
        "project_name": "400V/3kW Half-Bridge Power Converter",
        "pcb_type": "power_electronics",
        "temperature_rise_c": 10,
        "altitude_m": 0,
        "spacing_profile": "external_uncoated",
        "copper_oz": 1,
        "notes": (
            "Demo preset. 3 kW is the converter rating and is not used as a trace current. "
            "IPC-2221C uses the DC voltages. The shipped IEC 62368-1 cells cover AC mains "
            "up to 300 V rms and are not applied to the 400 V DC link."
        ),
        "voltages": [
            {
                "name": "DC_Link_HV",
                "kind": "mains_hv",
                "volts": 400,
                "waveform": "dc",
                "nets": ["DC_LINK", "PGND"],
            },
            {
                "name": "Gate_Drive",
                "kind": "selv",
                "volts": 15,
                "waveform": "dc",
                "nets": ["GATE_15V", "KELVIN_SRC"],
            },
            {
                "name": "Logic_Control",
                "kind": "selv",
                "volts": 3.3,
                "waveform": "dc",
                "nets": ["LOGIC_3V3"],
            },
        ],
        "currents": [
            {"net_class": "Switching_Node", "current_a": 15, "nets": ["SW_NODE"]},
            {"net_class": "Input_Bus", "current_a": 10, "nets": ["INPUT_BUS"]},
        ],
        "interfaces": [],
    }
