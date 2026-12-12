"""DFM notes and the Altium stackup file stay inside published numbers."""

from __future__ import annotations

import sys
import unittest
import xml.etree.ElementTree as ElementTree
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.advisor import analyze_dfm  # noqa: E402
from pcb_automation.engine import evaluate, load_design_input  # noqa: E402
from pcb_automation.engine.design_input import DesignInput  # noqa: E402
from pcb_automation.ui.demo_preset import half_bridge_demo  # noqa: E402
from pcb_automation.engine.vendors import JLCPCB_4L_7628  # noqa: E402
from pcb_automation.stackup_generator import render_stackupx  # noqa: E402

DESIGN = ROOT / "examples" / "sample_design_input.json"


class DfmTests(unittest.TestCase):
    def test_sample_warns_about_the_standard_pool_and_the_mains_slot(self) -> None:
        design = load_design_input(DESIGN)
        warnings = analyze_dfm(design, evaluate(design))
        titles = [item.title for item in warnings]
        self.assertIn("Below the 0.127 mm standard process pool", titles)
        self.assertIn("Mains isolation slot", titles)
        self.assertNotIn("Below the published JLCPCB trace or space minimum", titles)
        slot = next(item for item in warnings if item.title == "Mains isolation slot")
        self.assertNotIn("mm creepage", slot.impact.lower())

    def test_six_layers_and_buried_vias_are_called_out(self) -> None:
        design = load_design_input(DESIGN)
        payload = design_dict(design)
        payload["layer_count"] = 6
        payload["notes"] = "Use buried vias under the USB connector."
        revised = DesignInput.from_dict(payload)
        warnings = analyze_dfm(revised, evaluate(revised))
        titles = [item.title for item in warnings]
        self.assertIn("6-layer stackup", titles)
        self.assertTrue(any("buried" in title.lower() for title in titles))

    def test_dc_link_uses_the_hv_dc_note_instead_of_the_mains_slot(self) -> None:
        design = DesignInput.from_dict(half_bridge_demo())
        warnings = analyze_dfm(design, evaluate(design))
        titles = [item.title for item in warnings]
        self.assertNotIn("Mains isolation slot", titles)
        note = next(item for item in warnings if item.title == "High-voltage DC creepage check")
        self.assertEqual(note.severity, "Warning")
        self.assertIn("IEC 61800-5-1", note.impact)
        self.assertNotIn("mm creepage", note.impact.lower())


class StackupFileTests(unittest.TestCase):
    def test_four_layer_file_uses_the_published_prepreg_only(self) -> None:
        design = load_design_input(DESIGN)
        result = evaluate(design)
        text = render_stackupx(result.ruleset.stackup, JLCPCB_4L_7628)
        root = ElementTree.fromstring(text)
        self.assertEqual(root.tag, "LayerStackup")
        self.assertIn("0.2104mm", text)
        self.assertIn(">4.4<", text)
        self.assertIn("1oz", text)
        self.assertIn("0.5oz", text)
        self.assertIn("0.035mm", text)
        self.assertNotIn("1.065", text)
        unknown = [
            layer
            for layer in root.find("Layers")
            if layer.get("Known") == "false"
        ]
        self.assertTrue(unknown)
        self.assertIsNone(unknown[0].find("DielectricConstant"))
        self.assertIsNone(unknown[0].find("Thickness"))


def design_dict(design: DesignInput) -> dict:
    return {
        "schema_version": design.schema_version,
        "units": design.units,
        "project_name": design.project_name,
        "pcb_type": design.pcb_type,
        "manufacturer": design.manufacturer,
        "notes": design.notes,
        "temperature_rise_c": design.temperature_rise_c,
        "altitude_m": design.altitude_m,
        "spacing_profile": design.spacing_profile,
        "copper_oz": design.copper_oz,
        "layer_count": design.layer_count,
        "voltages": [
            {
                "name": item.name,
                "kind": item.kind,
                "volts": item.volts,
                "waveform": item.waveform,
                "nets": item.nets,
            }
            for item in design.voltages
        ],
        "currents": [
            {"net_class": item.net_class, "current_a": item.current_a, "nets": item.nets}
            for item in design.currents
        ],
        "interfaces": [
            {"family": item.family, "diff_pair_class": item.diff_pair_class, "pairs": item.pairs}
            for item in design.interfaces
        ],
    }


if __name__ == "__main__":
    unittest.main()
