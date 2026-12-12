"""The half-bridge demo uses calculated IPC spacing and skips the 300 V rms IEC case."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.advisor.iec62368 import compare_mains_barrier, iec_scope_note  # noqa: E402
from pcb_automation.engine import evaluate  # noqa: E402
from pcb_automation.engine.design_input import DesignInput  # noqa: E402
from pcb_automation.export.eda_exporter import render_router_constraints  # noqa: E402
from pcb_automation.export.kicad_dru import render_kicad_dru  # noqa: E402
from pcb_automation.ui.demo_preset import half_bridge_demo  # noqa: E402
from pcb_automation.ui.stackup_svg import render_stackup_svg  # noqa: E402


class HalfBridgeDemoTests(unittest.TestCase):
    def test_demo_calculates_ipc_and_skips_the_ac_mains_iec_table(self) -> None:
        document = half_bridge_demo()
        design = DesignInput.from_dict(document)
        result = evaluate(design)
        names = {item.name: item.volts for item in design.voltages}
        self.assertEqual(names["DC_Link_HV"], 400)
        self.assertEqual({item.net_class for item in design.currents}, {"Switching_Node", "Input_Bus"})
        gap = next(
            rule.constraints.gap
            for rule in result.ruleset.rules
            if rule.name == "Clearance_DC_Link_HV_Gate_Drive"
        )
        self.assertAlmostEqual(gap, 2.5, places=2)
        self.assertIsNone(compare_mains_barrier(design, result))
        note = iec_scope_note(design) or ""
        self.assertIn("400", note)
        self.assertIn("300 V rms", note)
        payload = json.loads(render_router_constraints(result.ruleset))
        self.assertEqual(payload["units"], "mm")
        self.assertTrue(any(item["gap_mm"] == 2.5 for item in payload["clearance"]))
        self.assertIn("(version 1)", render_kicad_dru(result.ruleset))
        self.assertIn('fill="#e2e8f0"', render_stackup_svg(result.ruleset.stackup))


if __name__ == "__main__":
    unittest.main()
