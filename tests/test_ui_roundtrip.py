"""Edited approval tables must be the document that is exported."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.engine import evaluate, load_design_input  # noqa: E402
from pcb_automation.ui import (  # noqa: E402
    apply_tables,
    build_design_payload,
    export_approved,
    parse_design,
    tables_from_ruleset,
)
from pcb_automation.units import format_length  # noqa: E402

DESIGN = ROOT / "examples" / "sample_design_input.json"


def _section(script: str, title: str) -> str:
    marker = "{ Layer class " + title + " }"
    start = script.index(marker)
    rest = script[start + len(marker) :]
    following = rest.find("\r\n  { ")
    return rest if following < 0 else rest[:following]


class FormPayloadTests(unittest.TestCase):
    def test_comma_separated_nets_match_the_design_schema(self) -> None:
        payload = build_design_payload(
            project_name="Front End",
            pcb_type="general",
            units="mm",
            manufacturer="JLCPCB",
            temperature_rise_c=10,
            altitude_m=0,
            spacing_profile="external_uncoated",
            copper_oz=1,
            layer_count=None,
            inner_copper_oz=None,
            notes="",
            voltages=[
                {
                    "name": "SELV_LV",
                    "kind": "selv",
                    "volts": 5,
                    "waveform": "dc",
                    "nets": "VCC, GND",
                }
            ],
            currents=[{"net_class": "SELV_LV", "current_a": 0.5, "nets": "VCC"}],
            interfaces=[
                {
                    "family": "usb2",
                    "diff_pair_class": "usbdiff",
                    "target_diff_ohm": None,
                    "pairs": "USB_DP",
                }
            ],
        )
        design = parse_design(payload)
        self.assertEqual(design.voltages[0].nets, ["VCC", "GND"])
        self.assertEqual(design.interfaces[0].family, "usb2")
        self.assertEqual(design.interfaces[0].pairs, ["USB_DP"])
        self.assertIsNone(design.interfaces[0].target_diff_ohm)


class ApprovalRoundtripTests(unittest.TestCase):
    def test_edits_reach_the_rul_file_and_the_class_script(self) -> None:
        ruleset = evaluate(load_design_input(DESIGN)).ruleset
        original_rul, original_pas = export_approved(ruleset)
        width = next(rule for rule in ruleset.rules if rule.name == "Width_Mains_HighCurrent")
        inner_width = width.constraints.layer_widths["MIDLAYER1"].preferred_width
        tables = tables_from_ruleset(ruleset)

        for row in tables["rules"]:
            if row["name"] == "Clearance_Mains_HV_SELV_LV":
                row["gap"] = 3.0
            if row["name"] == "Width_Mains_HighCurrent":
                row["preferred_width"] = 1.2
        for row in tables["stackup"]:
            if row["name"] == "Top":
                row["function"] = "Signal"
        for row in tables["net_classes"]:
            if row["name"] == "Mains_HV":
                row["nets"] = "L, N, PE"

        approved = apply_tables(ruleset, tables)
        rul_text, pas_text = export_approved(approved)
        clearance = next(
            line for line in rul_text.split("\r\n") if "NAME=Clearance_Mains_HV_SELV_LV|" in line
        )
        width_line = next(
            line for line in rul_text.split("\r\n") if "NAME=Width_Mains_HighCurrent|" in line
        )
        edited_gap = format_length(3.0, "mm")
        edited_width = format_length(1.2, "mm")
        kept_inner = format_length(inner_width, "mm")

        self.assertIn(f"GAP={edited_gap}", clearance)
        self.assertIn(f"GENERICCLEARANCE={edited_gap}", clearance)
        self.assertNotIn(f"GAP={edited_gap}", original_rul)
        self.assertIn(f"PREFEREDWIDTH={edited_width}", width_line)
        self.assertNotIn("TOPLAYER_PREFWIDTH=", width_line)
        self.assertIn(f"MIDLAYER3_PREFWIDTH={kept_inner}", width_line)
        self.assertNotEqual(edited_width, kept_inner)

        self.assertIn("ObjClass.AddMemberByName('PE');", pas_text)
        self.assertNotIn("ObjClass.AddMemberByName('PE');", original_pas)
        signal = _section(pas_text, "Signal_Layers")
        high_speed = _section(pas_text, "HighSpeed_Layers")
        self.assertIn("AddLayerMember(eTopLayer);", signal)
        self.assertNotIn("AddLayerMember(eTopLayer);", high_speed)
        self.assertIn("AddLayerMember(eBottomLayer);", high_speed)

    def test_empty_editor_cells_do_not_erase_the_active_constraint(self) -> None:
        ruleset = evaluate(load_design_input(DESIGN)).ruleset
        tables = tables_from_ruleset(ruleset)
        for row in tables["rules"]:
            if row["kind"] == "Width":
                row["gap"] = float("nan")
                row["min_gap"] = float("nan")
        approved = apply_tables(ruleset, tables)
        width = next(rule for rule in approved.rules if rule.kind == "Width")
        self.assertIsNotNone(width.constraints.preferred_width)
        self.assertGreater(width.constraints.preferred_width, 0)


if __name__ == "__main__":
    unittest.main()
