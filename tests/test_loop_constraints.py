"""Switching and gate loop targets stay outside evaluate() and the .RUL writer."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.advisor.loop_constraints import (  # noqa: E402
    analyze_loops,
    loop_checklist_markdown,
    render_loop_kicad,
)
from pcb_automation.engine import evaluate  # noqa: E402
from pcb_automation.engine.design_input import CurrentLoad, DesignInput, VoltageDomain  # noqa: E402
from pcb_automation.engine.rule_engine import analyze_loops as engine_analyze  # noqa: E402
from pcb_automation.export.eda_exporter import build_signoff, render_router_constraints  # noqa: E402
from pcb_automation.export.kicad_dru import render_kicad_dru  # noqa: E402
from pcb_automation.ui.demo_preset import half_bridge_demo  # noqa: E402


def _design(**kwargs) -> DesignInput:
    payload = {
        "pcb_type": "power_electronics",
        "voltages": [],
        "currents": [],
        "notes": "",
    }
    payload.update(kwargs)
    return DesignInput(**payload)


class LoopConstraintTests(unittest.TestCase):
    def test_names_are_tokens_and_logic_is_not_a_gate(self) -> None:
        design = _design(
            voltages=[
                VoltageDomain("Logic_Control", "selv", 3.3, "dc", ["LOGIC_3V3", "PHOTO", "SLOW"]),
            ]
        )
        self.assertEqual(analyze_loops(design), [])

    def test_half_bridge_demo_sets_targets_without_changing_ipc_clearance(self) -> None:
        design = DesignInput.from_dict(half_bridge_demo())
        result = evaluate(design)
        gap = next(
            rule.constraints.gap
            for rule in result.ruleset.rules
            if rule.name == "Clearance_DC_Link_HV_Gate_Drive"
        )
        self.assertAlmostEqual(gap, 2.5, places=2)
        assert result.ruleset.stackup is not None
        self.assertEqual(result.ruleset.stackup.layer_count, 4)
        self.assertEqual(result.ruleset.stackup.layers[1].function, "GND")
        self.assertTrue(
            any(
                "High di/dt power commutation loops require a dedicated adjacent return plane"
                in item.summary
                for item in result.decisions
            )
        )
        loops = engine_analyze(design)
        by_type = {item.loop_type: item for item in loops}
        power = by_type["power_commutation"]
        gate = by_type["gate_drive"]
        self.assertEqual(power.target_max_inductance_nh, 15)
        self.assertTrue(power.requires_adjacent_return_plane)
        self.assertIn("Logic_Control", power.avoid_plane_overlap_with_sensitive_nets)
        self.assertIn("SW_NODE", power.nets)
        self.assertIn("PGND", power.nets)
        self.assertEqual(gate.target_max_inductance_nh, 10)
        self.assertEqual(gate.max_trace_length_mm, 20)
        self.assertFalse(gate.requires_adjacent_return_plane)
        self.assertIn("KELVIN_SRC", gate.nets)
        electrical = render_kicad_dru(result.ruleset)
        self.assertNotIn("(constraint length", electrical)
        combined = electrical + render_loop_kicad(result.ruleset, loops)
        self.assertIn("(constraint length (max 20mm))", combined)
        self.assertIn("A.NetClass == 'Switching_Node'", combined)
        self.assertIn("(constraint clearance (min 2.5mm))", combined)
        self.assertIn("B.NetClass == 'Logic_Control'", combined)
        payload = json.loads(render_router_constraints(result.ruleset, loops))
        self.assertEqual(payload["critical_loops"][0]["loop_type"], "power_commutation")
        self.assertEqual(payload["critical_loops"][0]["target_max_inductance_nh"], 15)
        signoff = build_signoff(design, result)
        self.assertIn("## Switching & Gate Loop Stray Inductance Checklist", signoff.markdown)
        self.assertIn("Loop layout notes", signoff.summary)
        self.assertIn("(constraint length (max 20mm))", signoff.kicad_dru)
        self.assertIn("Loop_Switching_Node_Logic_Control", combined)
        self.assertIn("not extracted from board geometry", loop_checklist_markdown(loops))

    def test_locked_two_layer_count_is_kept(self) -> None:
        document = half_bridge_demo()
        document["layer_count"] = 2
        result = evaluate(DesignInput.from_dict(document))
        assert result.ruleset.stackup is not None
        self.assertEqual(result.ruleset.stackup.layer_count, 2)

    def test_gan_note_uses_the_five_nanohenry_target(self) -> None:
        design = _design(
            notes="GaN half bridge",
            currents=[CurrentLoad("Switching_Node", 15, ["SW_NODE"])],
        )
        loops = analyze_loops(design)
        self.assertEqual(loops[0].target_max_inductance_nh, 5)
        self.assertIn("5 nH", loops[0].note)

    def test_phase_and_bus_keywords_open_a_power_loop(self) -> None:
        design = _design(
            voltages=[VoltageDomain("Power_Stage", "selv", 48, "dc", ["PHASE_A", "BUS+"])],
        )
        loops = analyze_loops(design)
        self.assertEqual(loops[0].loop_type, "power_commutation")
        self.assertIn("PHASE_A", loops[0].nets)
        self.assertIn("BUS+", loops[0].nets)


if __name__ == "__main__":
    unittest.main()
