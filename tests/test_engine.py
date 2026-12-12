"""Phase 2 locks IPC-2221 numbers and the decisions built from them."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.engine import (  # noqa: E402
    DesignInput,
    EngineError,
    evaluate,
    load_design_input,
)
from pcb_automation.engine.design_input import (  # noqa: E402
    CurrentLoad,
    ImpedanceInput,
    InterfaceInput,
    VoltageDomain,
)
from pcb_automation.engine.impedance import microstrip_zdiff  # noqa: E402
from pcb_automation.engine.ipc2221 import conductor_spacing_mm, trace_width  # noqa: E402
from pcb_automation.serializer import RuleSerializer  # noqa: E402
from pcb_automation.units import format_length  # noqa: E402

SAMPLE = ROOT / "examples" / "sample_design_input.json"


def _rule(result, name: str):
    return next(rule for rule in result.ruleset.rules if rule.name == name)


class Ipc2221Tests(unittest.TestCase):
    def test_600v_internal_matches_the_published_example(self) -> None:
        self.assertAlmostEqual(conductor_spacing_mm(600, "B1"), 0.50, places=6)

    def test_mains_peak_uses_the_301_to_500_band(self) -> None:
        peak = 230 * (2**0.5)
        self.assertAlmostEqual(conductor_spacing_mm(peak, "B2"), 2.5, places=6)
        self.assertAlmostEqual(conductor_spacing_mm(peak, "B4"), 1.6, places=6)

    def test_external_1a_matches_the_published_chart(self) -> None:
        width = trace_width(1, 10, 1, internal=False)
        self.assertAlmostEqual(width.width_mil, 11.8, delta=0.2)
        self.assertFalse(width.extrapolated)

    def test_low_temperature_is_marked_extrapolated(self) -> None:
        width = trace_width(1, 5, 1, internal=False)
        self.assertTrue(width.extrapolated)


class ImpedanceTests(unittest.TestCase):
    def test_microstrip_forward_value(self) -> None:
        # w = h = 0.2 mm, s = 0.15 mm, t = 0.035 mm, εr = 4.3.
        # Z0 ≈ 66.0 ohm and Zdiff ≈ 101.2 ohm from the IPC-2141 equations.
        zdiff = microstrip_zdiff(0.2, 0.15, 0.2, 0.035, 4.3)
        self.assertAlmostEqual(zdiff, 101.2, delta=0.5)


class EngineTests(unittest.TestCase):
    def test_sample_builds_a_four_layer_draft(self) -> None:
        result = evaluate(load_design_input(SAMPLE))
        stackup = result.ruleset.stackup
        self.assertIsNotNone(stackup)
        assert stackup is not None
        self.assertEqual(stackup.layer_count, 4)
        self.assertEqual(
            [layer.function for layer in stackup.layers],
            ["HighSpeed", "GND", "Power", "HighSpeed"],
        )
        self.assertEqual(stackup.layers[2].copper_weight_oz, 0.5)
        isolation = _rule(result, "Clearance_Mains_HV_SELV_LV")
        self.assertAlmostEqual(isolation.constraints.gap, 2.5, places=6)
        general = _rule(result, "Clearance_All")
        self.assertAlmostEqual(general.constraints.gap, 0.1, places=6)
        power = _rule(result, "Width_Mains_HighCurrent")
        self.assertAlmostEqual(power.constraints.preferred_width, 0.782, delta=0.02)
        self.assertGreater(power.constraints.layer_widths["MIDLAYER1"].min_width, 1.0)
        diff = _rule(result, "Diff_usbdiff")
        self.assertGreater(diff.constraints.preferred_width, 0)
        text = RuleSerializer().serialize(result.ruleset)
        text.encode("latin-1")
        self.assertIn("GAP=98.4252mil", text)
        self.assertIn(format_length(2.5, "mm"), text)
        self.assertTrue(
            any("IEC 62368-1" in item.summary for item in result.decisions)
        )
        impedance = next(item for item in result.decisions if item.topic == "impedance")
        self.assertFalse(impedance.extrapolated)
        self.assertIn("90", impedance.summary)

    def test_usb_cannot_be_forced_onto_two_layers(self) -> None:
        design = load_design_input(SAMPLE)
        design.layer_count = 2
        with self.assertRaises(EngineError):
            evaluate(design)

    def test_quiet_board_stays_on_two_layers(self) -> None:
        result = evaluate(
            DesignInput(
                pcb_type="general",
                voltages=[VoltageDomain("Logic_3V3", "selv", 3.3, nets=["VCC"])],
                currents=[CurrentLoad("Logic_3V3", 0.2, nets=["VCC"])],
            )
        )
        assert result.ruleset.stackup is not None
        self.assertEqual(result.ruleset.stackup.layer_count, 2)
        self.assertEqual(
            [layer.function for layer in result.ruleset.stackup.layers],
            ["Signal", "GND"],
        )
        self.assertAlmostEqual(_rule(result, "Clearance_All").constraints.gap, 0.1, places=6)

    def test_ddr_and_ethernet_request_eight_layers_without_inventing_geometry(self) -> None:
        result = evaluate(
            DesignInput(
                pcb_type="high_speed_digital",
                interfaces=[
                    InterfaceInput("ddr", "DDR_CLK", target_diff_ohm=100),
                    InterfaceInput("ethernet", "ETH_DIFF"),
                ],
            )
        )
        assert result.ruleset.stackup is not None
        self.assertEqual(result.ruleset.stackup.layer_count, 8)
        self.assertFalse(any(rule.kind == "DiffPairsRouting" for rule in result.ruleset.rules))
        self.assertTrue(any("not solved" in item.summary for item in result.decisions))

    def test_unknown_vendor_requires_explicit_limits(self) -> None:
        with self.assertRaises(EngineError):
            evaluate(DesignInput(pcb_type="general", manufacturer="PCBWay"))

    def test_missing_pcie_target_is_refused(self) -> None:
        with self.assertRaises(EngineError):
            evaluate(
                DesignInput(
                    pcb_type="high_speed_digital",
                    interfaces=[InterfaceInput("pcie", "PCIE_DIFF")],
                    impedance=ImpedanceInput(er=4.2, dielectric_height=0.2),
                )
            )


if __name__ == "__main__":
    unittest.main()
