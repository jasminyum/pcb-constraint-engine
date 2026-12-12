"""Phase 1 locks the Altium .RUL field order and the millimetre conversion."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.models.schema import (  # noqa: E402
    ClearanceConstraints,
    DesignRule,
    RuleSet,
    SchemaError,
    Scope,
    ScopeRef,
    load_ruleset,
)
from pcb_automation.serializer.rule_serializer import (  # noqa: E402
    RuleSerializationError,
    RuleSerializer,
)
from pcb_automation.units import format_impedance, format_length  # noqa: E402

SAMPLE = ROOT / "examples" / "sample_ruleset.json"
SPEC_CLEARANCE = (
    "SELECTION=FALSE|LAYER=TOP|LOCKED=FALSE|POLYGONOUTLINE=FALSE|USERROUTED=TRUE|"
    "KEEPOUT=FALSE|UNIONINDEX=0|RULEKIND=Clearance|NETSCOPE=DifferentNets|"
    "LAYERKIND=SameLayer|SCOPE1EXPRESSION=InNetClass('Mains_HV')|"
    "SCOPE2EXPRESSION=InNetClass('SELV_LV')|NAME=Clearance_Isolation_Barrier|"
    "ENABLED=TRUE|PRIORITY=2|COMMENT= |UNIQUEID=GJLUJTDS|"
    "DEFINEDBYLOGICALDOCUMENT=FALSE|GAP=314.9606mil|GENERICCLEARANCE=314.9606mil|"
    "IGNOREPADTOPADCLEARANCEINFOOTPRINT=FALSE|OBJECTCLEARANCES= "
)


def _rule_line(line: str) -> str:
    return line.removesuffix("\u00b6")


def _fields(line: str) -> dict[str, str]:
    return dict(part.split("=", 1) for part in _rule_line(line).split("|"))


def _keys(line: str) -> list[str]:
    return [part.split("=", 1)[0] for part in _rule_line(line).split("|")]


class FormatTests(unittest.TestCase):
    def test_spec_length_vectors(self) -> None:
        expected = {
            8: "314.9606mil",
            0.25: "9.8425mil",
            4: "157.4803mil",
            0.15: "5.9055mil",
            0.18: "7.0866mil",
            0.2: "7.874mil",
            0.3: "11.811mil",
            0.23: "9.0551mil",
            5: "196.8504mil",
        }
        for millimetres, token in expected.items():
            self.assertEqual(format_length(millimetres, "mm"), token)

    def test_integer_mils_drop_the_decimal(self) -> None:
        self.assertEqual(format_length(10, "mil"), "10mil")

    def test_impedance_uses_six_decimals(self) -> None:
        self.assertEqual(format_impedance(50), "50.000000")


class ClearanceLineTests(unittest.TestCase):
    def test_matches_the_spec_example(self) -> None:
        ruleset = RuleSet(
            units="mm",
            rules=[
                DesignRule(
                    kind="Clearance",
                    name="Clearance_Isolation_Barrier",
                    priority=2,
                    unique_id="GJLUJTDS",
                    scope=Scope(
                        net_scope="DifferentNets",
                        scope1=ScopeRef.net_class("Mains_HV"),
                        scope2=ScopeRef.net_class("SELV_LV"),
                    ),
                    constraints=ClearanceConstraints(gap=8, generic_clearance=8),
                )
            ],
        )
        text = RuleSerializer().serialize(ruleset)
        self.assertEqual(text, SPEC_CLEARANCE + "\u00b6\r\n")
        self.assertEqual(_fields(text.strip("\r\n"))["COMMENT"], " ")
        self.assertEqual(_fields(text.strip("\r\n"))["OBJECTCLEARANCES"], " ")


class PriorityTests(unittest.TestCase):
    def _clearance(self, name: str, scope1: ScopeRef, scope2: ScopeRef) -> DesignRule:
        return DesignRule(
            kind="Clearance",
            name=name,
            scope=Scope(net_scope="DifferentNets", scope1=scope1, scope2=scope2),
            constraints=ClearanceConstraints(gap=0.2),
        )

    def test_missing_priorities_rank_specific_scopes_first(self) -> None:
        general = self._clearance("Clearance_All", ScopeRef.all(), ScopeRef.all())
        specific = self._clearance(
            "Clearance_Isolation_Barrier",
            ScopeRef.net_class("Mains_HV"),
            ScopeRef.net_class("SELV_LV"),
        )
        text = RuleSerializer().serialize(RuleSet(rules=[general, specific]))
        lines = text.split("\r\n")[:-1]
        self.assertEqual(_fields(lines[0])["NAME"], "Clearance_Isolation_Barrier")
        self.assertEqual(_fields(lines[0])["PRIORITY"], "1")
        self.assertEqual(_fields(lines[1])["NAME"], "Clearance_All")
        self.assertEqual(_fields(lines[1])["PRIORITY"], "2")
        self.assertIsNone(general.priority)
        self.assertIsNone(specific.priority)

    def test_approved_priorities_are_kept(self) -> None:
        ruleset = load_ruleset(SAMPLE)
        isolation = next(rule for rule in ruleset.rules if rule.name == "Clearance_Isolation_Barrier")
        rendered = _fields(
            next(
                line
                for line in RuleSerializer().serialize(ruleset).split("\r\n")
                if "NAME=Clearance_Isolation_Barrier|" in line
            )
        )
        self.assertEqual(isolation.priority, 1)
        self.assertEqual(rendered["PRIORITY"], "1")

    def test_partial_priorities_are_rejected(self) -> None:
        rules = [
            self._clearance("Clearance_All", ScopeRef.all(), ScopeRef.all()),
            self._clearance(
                "Clearance_Isolation_Barrier",
                ScopeRef.net_class("Mains_HV"),
                ScopeRef.net_class("SELV_LV"),
            ),
        ]
        rules[0].priority = 1
        with self.assertRaises(RuleSerializationError):
            RuleSerializer().serialize(RuleSet(rules=rules))


class WidthAndDiffTests(unittest.TestCase):
    def test_sample_width_and_diff_pair_shape(self) -> None:
        text = RuleSerializer().serialize(load_ruleset(SAMPLE))
        lines = { _fields(line)["RULEKIND"]: line for line in text.split("\r\n") if line }
        width_keys = _keys(lines["Width"])
        diff_keys = _keys(lines["DiffPairsRouting"])

        self.assertLess(width_keys.index("PREFEREDWIDTH"), width_keys.index("MIDLAYER3_MINWIDTH"))
        self.assertLess(width_keys.index("MIDLAYER30_PREFWIDTH"), width_keys.index("MINIMP"))
        self.assertEqual(width_keys[-3:], ["MINIMP", "MAXIMP", "FAVIMP"])
        self.assertNotIn("TOPLAYER_MINWIDTH", width_keys)
        self.assertNotIn("MIDLAYER1_MINWIDTH", width_keys)
        self.assertNotIn("MIDLAYER2_MINWIDTH", width_keys)
        self.assertNotIn("BOTTOMLAYER_MINWIDTH", width_keys)
        self.assertNotIn("PREFERREDWIDTH", width_keys)
        width = _fields(lines["Width"])
        self.assertEqual(width["MINLIMIT"], "9.8425mil")
        self.assertEqual(width["PREFEREDWIDTH"], "157.4803mil")
        self.assertEqual(width["MAXLIMIT"], "314.9606mil")
        self.assertEqual(width["MIDLAYER3_PREFWIDTH"], "157.4803mil")
        self.assertEqual(width["SCOPE1EXPRESSION"], "InNetClass('Mains_HighCurrent')")
        self.assertEqual(width["FAVIMP"], "50.000000")
        self.assertEqual(width["COMMENT"], "high current routing rule")

        self.assertLess(diff_keys.index("MOSTFREQGAP"), diff_keys.index("TOPLAYER_MINWIDTH"))
        self.assertLess(diff_keys.index("MIDLAYER30_PREFWIDTH"), diff_keys.index("BOTTOMLAYER_MINWIDTH"))
        self.assertEqual(diff_keys[-1], "MAXUNCOUPLEDLENGTH")
        self.assertEqual(diff_keys.index("MAXUNCOUPLEDLENGTH") - diff_keys.index("MOSTFREQGAP") - 1, 96)
        diff = _fields(lines["DiffPairsRouting"])
        self.assertEqual(diff["SCOPE1EXPRESSION"], "InDifferentialPairClass('usbdiff')")
        self.assertEqual(diff["MINLIMIT"], "5.9055mil")
        self.assertEqual(diff["MOSTFREQGAP"], "7.0866mil")
        self.assertEqual(diff["MAXLIMIT"], "9.8425mil")
        self.assertEqual(diff["TOPLAYER_MINWIDTH"], "7.874mil")
        self.assertEqual(diff["TOPLAYER_MAXWIDTH"], "11.811mil")
        self.assertEqual(diff["TOPLAYER_PREFWIDTH"], "9.0551mil")
        self.assertEqual(diff["MAXUNCOUPLEDLENGTH"], "196.8504mil")
        self.assertEqual(diff["UNIQUEID"], "CEIAXSHY")

    def test_file_is_latin1_crlf_with_the_altium_record_mark(self) -> None:
        serializer = RuleSerializer()
        text = serializer.serialize(load_ruleset(SAMPLE))
        raw = text.encode("latin-1")
        self.assertTrue(raw.endswith(b"\xb6\r\n"))
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        self.assertTrue(text.startswith("SELECTION=FALSE|"))
        self.assertTrue(all(line.endswith("\u00b6") for line in text.split("\r\n") if line))
        destination = serializer.serialize_to_file(
            load_ruleset(SAMPLE), ROOT / "output" / "sample.RUL"
        )
        self.assertEqual(destination.read_bytes(), raw)


class SchemaTests(unittest.TestCase):
    def test_sample_round_trip_keeps_the_rul_text(self) -> None:
        from pcb_automation.models.schema import RuleSet as Document

        original = load_ruleset(SAMPLE)
        self.assertEqual(original.stackup.layer_count if original.stackup else 0, 4)
        self.assertEqual(
            [layer.function for layer in original.stackup.layers] if original.stackup else [],
            ["HighSpeed", "GND", "Power", "Signal"],
        )
        cloned = Document.from_dict(original.to_dict())
        serializer = RuleSerializer()
        self.assertEqual(serializer.serialize(original), serializer.serialize(cloned))

    def test_unknown_field_is_rejected(self) -> None:
        with self.assertRaises(SchemaError):
            RuleSet.from_dict({"units": "mm", "rules": [], "voltage": 230})

    def test_width_range_is_rejected(self) -> None:
        with self.assertRaises(SchemaError):
            RuleSet.from_dict(
                {
                    "units": "mm",
                    "rules": [
                        {
                            "kind": "Width",
                            "name": "Width_Bad",
                            "constraints": {
                                "min_width": 1,
                                "preferred_width": 0.2,
                                "max_width": 0.5,
                            },
                        }
                    ],
                }
            )

    def test_generated_unique_id_is_eight_uppercase_letters(self) -> None:
        issued = iter(["AAAAAAAA", "AAAAAAAB"])
        text = RuleSerializer(id_factory=lambda: next(issued)).serialize(
            RuleSet(
                rules=[
                    DesignRule(
                        kind="Clearance",
                        name="Clearance_All",
                        constraints=ClearanceConstraints(gap=0.2),
                    )
                ]
            )
        )
        self.assertEqual(_fields(text.strip("\r\n"))["UNIQUEID"], "AAAAAAAA")

    def test_schema_file_is_json(self) -> None:
        document = json.loads((ROOT / "schemas" / "ruleset.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(document["properties"]["units"]["enum"], ["mm", "mil"])


if __name__ == "__main__":
    unittest.main()
