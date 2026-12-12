"""The generated DelphiScript must create every class the .RUL file names."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.engine import evaluate, load_design_input  # noqa: E402
from pcb_automation.models import load_ruleset  # noqa: E402
from pcb_automation.models.schema import (  # noqa: E402
    ClearanceConstraints,
    DesignRule,
    LayerClass,
    RuleSet,
    Scope,
    ScopeRef,
    Stackup,
    StackupLayer,
)
from pcb_automation.scripting import ClassScriptGenerator, ScriptError  # noqa: E402

SAMPLE = ROOT / "examples" / "sample_ruleset.json"
DESIGN = ROOT / "examples" / "sample_design_input.json"


class ClassScriptTests(unittest.TestCase):
    def test_sample_ruleset_binds_all_three_class_kinds(self) -> None:
        script = ClassScriptGenerator().generate(load_ruleset(SAMPLE))
        script.encode("ascii")
        self.assertIn("Procedure CreatePcbClasses;", script)
        self.assertIn("eClassMemberKind_Net, 'Mains_HV'", script)
        self.assertIn("ObjClass.AddMemberByName('L');", script)
        self.assertIn("ObjClass.AddMemberByName('N');", script)
        self.assertIn("eClassMemberKind_DifferentialPair, 'usbdiff'", script)
        self.assertIn("ObjClass.AddMemberByName('USB_DP');", script)
        self.assertIn("eClassMemberKind_Layer, 'HighSpeed_Layers'", script)
        self.assertIn("ObjClass.AddLayerMember(eTopLayer);", script)
        self.assertIn("ObjClass.AddLayerMember(eBottomLayer);", script)
        self.assertNotIn("eDifferentialPairObject", script)
        self.assertTrue(script.endswith("\r\n"))
        self.assertNotIn("\n", script.replace("\r\n", ""))

    def test_engine_stackup_maps_inner_layers_to_mid_layers(self) -> None:
        ruleset = evaluate(load_design_input(DESIGN)).ruleset
        script = ClassScriptGenerator().generate(ruleset)
        self.assertIn("eClassMemberKind_Layer, 'GND_Layers'", script)
        self.assertIn("ObjClass.AddLayerMember(eMidLayer1);", script)
        self.assertIn("eClassMemberKind_Layer, 'Power_Layers'", script)
        self.assertIn("ObjClass.AddLayerMember(eMidLayer2);", script)
        self.assertIn("eClassMemberKind_Net, 'Mains_HV'", script)
        self.assertIn("eClassMemberKind_DifferentialPair, 'usbdiff'", script)

    def test_rule_scope_creates_a_class_that_has_no_member_list(self) -> None:
        ruleset = RuleSet(
            rules=[
                DesignRule(
                    kind="Clearance",
                    name="Clearance_Custom",
                    scope=Scope(
                        net_scope="DifferentNets",
                        scope1=ScopeRef("expression", expression="InNetClass('CustomHV')"),
                        scope2=ScopeRef.all(),
                    ),
                    constraints=ClearanceConstraints(gap=0.2),
                )
            ]
        )
        script = ClassScriptGenerator().generate(ruleset)
        self.assertIn("eClassMemberKind_Net, 'CustomHV'", script)
        self.assertNotIn("AddMemberByName", script)

    def test_unknown_layer_is_reported_and_not_given_a_constant(self) -> None:
        ruleset = RuleSet(
            stackup=Stackup(
                layer_count=2,
                layers=[
                    StackupLayer(1, "Top", "Signal"),
                    StackupLayer(2, "Bottom", "GND"),
                ],
            ),
            layer_classes=[LayerClass("Power_Layers", ["Power"])],
        )
        script = ClassScriptGenerator().generate(ruleset)
        self.assertIn("eClassMemberKind_Layer, 'Power_Layers'", script)
        self.assertIn("layer Power is not in the stackup", script)
        self.assertNotIn("AddLayerMember", script)
        self.assertIn("Unresolved layers: Power", script)

    def test_duplicate_stackup_name_is_rejected(self) -> None:
        ruleset = RuleSet(
            stackup=Stackup(
                layer_count=2,
                layers=[
                    StackupLayer(1, "Copper", "Signal"),
                    StackupLayer(2, "Copper", "GND"),
                ],
            )
        )
        with self.assertRaises(ScriptError):
            ClassScriptGenerator().generate(ruleset)

    def test_script_file_is_written(self) -> None:
        destination = ClassScriptGenerator().write(
            load_ruleset(SAMPLE), ROOT / "output" / "sample_classes.pas"
        )
        self.assertTrue(destination.read_text(encoding="ascii").startswith("{ pcb-automation"))


if __name__ == "__main__":
    unittest.main()
