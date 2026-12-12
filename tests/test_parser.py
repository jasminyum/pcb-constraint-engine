"""Netlist and BOM discovery must fill a design-input document without sizing traces."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.advisor import build_playbook  # noqa: E402
from pcb_automation.assistant import describe_changes
from pcb_automation.assistant.copilot import (  # noqa: E402
    apply_document_requirements,
    apply_explicit_edits,
    sanitize_design_document,
)
from pcb_automation.engine import EngineError, evaluate, load_design_input  # noqa: E402
from pcb_automation.engine.design_input import DesignInput  # noqa: E402
from pcb_automation.parser import analyze_schematic  # noqa: E402

NETLIST = (ROOT / "examples" / "sample_netlist.net").read_text(encoding="utf-8")
BOM = (ROOT / "examples" / "sample_bom.csv").read_text(encoding="utf-8")
DESIGN = ROOT / "examples" / "sample_design_input.json"


class ParserTests(unittest.TestCase):
    def test_netlist_and_bom_fill_mains_usb_and_power_rails(self) -> None:
        found = analyze_schematic(NETLIST, BOM)
        design = DesignInput.from_dict(found.document)
        mains = next(item for item in design.voltages if item.name == "Mains_HV")
        self.assertEqual(mains.kind, "mains_hv")
        self.assertEqual(mains.volts, 230)
        self.assertEqual(mains.waveform, "ac_rms")
        self.assertEqual(mains.nets, ["AC_L", "AC_N"])
        rail_names = {item.name for item in design.voltages if item.kind == "selv"}
        self.assertIn("SELV_5V", rail_names)
        self.assertIn("SELV_3V3", rail_names)
        usb = next(item for item in design.interfaces if item.family == "usb2")
        self.assertEqual(usb.diff_pair_class, "usbdiff")
        self.assertIn("USB_", usb.pairs)
        self.assertIsNone(usb.target_diff_ohm)
        ethernet = next(item for item in design.interfaces if item.family == "ethernet")
        self.assertIn("ETH_TX", ethernet.pairs)
        ddr = next(item for item in design.interfaces if item.family == "ddr")
        self.assertIsNone(ddr.target_diff_ohm)
        self.assertIn("ddr", found.needs_target)
        self.assertIn("230 V mains", found.summary)
        self.assertIn("USB 2.0", found.summary)
        self.assertIn("power rails", found.summary)
        self.assertEqual(design.pcb_type, "mixed_signal")

    def test_usb_board_without_ddr_can_be_evaluated(self) -> None:
        text = "\n".join(
            [
                "(",
                "USB_DP",
                "U2-2",
                ")",
                "(",
                "USB_DM",
                "U2-3",
                ")",
                "(",
                "+5V",
                "U2-1",
                ")",
            ]
        )
        found = analyze_schematic(text)
        found.document["manufacturer"] = "JLCPCB"
        result = evaluate(DesignInput.from_dict(found.document))
        self.assertTrue(any(rule.kind == "DiffPairsRouting" for rule in result.ruleset.rules))
        self.assertFalse(found.needs_impedance_target)

    def test_missing_pcie_target_is_still_refused_by_the_engine(self) -> None:
        text = "(\nPCIE_TXP\nU1-1\n)\n(\nPCIE_TXN\nU1-2\n)\n"
        found = analyze_schematic(text)
        self.assertIn("pcie", found.needs_target)
        with self.assertRaises(EngineError):
            evaluate(DesignInput.from_dict(found.document))


class PlaybookTests(unittest.TestCase):
    def test_sample_guide_warns_about_the_reference_plane_and_iec(self) -> None:
        design = load_design_input(DESIGN)
        result = evaluate(design)
        guide = build_playbook(design, result)
        text = guide.markdown()
        self.assertIn("IEC 62368-1", text)
        self.assertIn("USB_DP", text)
        self.assertIn("do not split", text)
        self.assertIn("stitching vias", text)
        self.assertNotIn("mm creepage", text.lower())


class ChangeSummaryTests(unittest.TestCase):
    def test_width_change_is_described_from_the_engine_results(self) -> None:
        design = load_design_input(DESIGN)
        before = evaluate(design)
        warmer = DesignInput.from_dict({**design_dict(design), "temperature_rise_c": 20})
        after = evaluate(warmer)
        summary = describe_changes(before, after)
        self.assertIn("Width_Mains_HighCurrent changed from", summary)
        self.assertIn("mm to", summary)

    def test_added_pair_is_described_when_the_routing_rule_stays(self) -> None:
        design = load_design_input(DESIGN)
        before = evaluate(design)
        previous = design_dict(design)
        revised = design_dict(design)
        revised["interfaces"][0]["pairs"] = ["USB_DP", "USB_DP2"]
        after = evaluate(DesignInput.from_dict(revised))
        summary = describe_changes(before, after, previous, revised)
        self.assertIn("Added USB_DP2 to usbdiff", summary)

    def test_generic_add_pair_appends_a_name_when_the_model_does_not(self) -> None:
        document = design_dict(load_design_input(DESIGN))
        revised = apply_explicit_edits(document, "add one more diff pair", design_dict(load_design_input(DESIGN)))
        self.assertEqual(revised["interfaces"][0]["pairs"], ["USB_DP", "USB_DP2"])

    def test_document_requirements_replace_the_sample_board(self) -> None:
        document = design_dict(load_design_input(DESIGN))
        passage = """
        HARDWARE DESIGN DOCUMENT
        Hybrid Relay Smart Heater Controller
        Maximum load current 13 A RMS
        Layer count 2 layers, standard 1.6 mm FR4
        2 oz recommended for 13 A current-carrying traces
        minimum 3 mm clearance, 6 mm creepage between mains and low-voltage
        ESP32 programming: USB-C connector
        """
        revised = apply_document_requirements(
            "update the design according to document",
            document,
            passage,
        )
        design = DesignInput.from_dict(revised)
        result = evaluate(design)
        self.assertEqual(design.project_name, "Hybrid Relay Smart Heater Controller")
        self.assertEqual(design.layer_count, 2)
        self.assertEqual(design.copper_oz, 2)
        self.assertEqual(design.currents[0].current_a, 13)
        self.assertEqual(design.interfaces, [])
        self.assertEqual(result.ruleset.stackup.layer_count, 2)
        self.assertIn("6 mm creepage", design.notes)
        self.assertIn("not calculated", design.notes)

    def test_converter_document_replaces_the_previous_mains_design(self) -> None:
        document = design_dict(load_design_input(DESIGN))
        document["layer_count"] = 2
        document["copper_oz"] = 2
        document["currents"][0]["current_a"] = 13
        passage = (
            "A High Efficiency and High Power Density Partial Power Buck-Boost Converter. "
            "input voltage range (38 V to 72 V DC) and a fixed output voltage of 107 V DC. "
            "waveforms under 450 W."
        )
        revised = apply_document_requirements(
            "lets design a buck boost converter like the document",
            document,
            passage,
        )
        revised = sanitize_design_document(revised)
        design = DesignInput.from_dict(revised)
        self.assertEqual(design.project_name, "Partial Power Buck-Boost Converter")
        self.assertIsNone(design.layer_count)
        self.assertEqual(design.copper_oz, 1)
        self.assertEqual(design.currents, [])
        self.assertEqual([(item.name, item.kind, item.volts) for item in design.voltages], [("VIN", "selv", 72), ("VOUT", "selv", 107)])
        self.assertNotIn("13", design.notes)

    def test_dc_voltage_kind_is_accepted_as_selv(self) -> None:
        revised = sanitize_design_document(
            {"pcb_type": "power_electronics", "voltages": [{"name": "VOUT", "kind": "dc", "volts": 107, "waveform": "dc", "nets": ["VOUT"]}]}
        )
        design = DesignInput.from_dict(revised)
        self.assertEqual(design.voltages[0].kind, "selv")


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
            {
                "family": item.family,
                "diff_pair_class": item.diff_pair_class,
                "pairs": item.pairs,
            }
            for item in design.interfaces
        ],
    }


if __name__ == "__main__":
    unittest.main()
