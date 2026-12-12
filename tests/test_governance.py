"""Team profiles lock only published numbers, and deviations are recorded."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.engine import evaluate, load_design_input  # noqa: E402
from pcb_automation.engine.rule_engine import kpi_cards  # noqa: E402
from pcb_automation.export.eda_exporter import build_signoff  # noqa: E402
from pcb_automation.governance import (  # noqa: E402
    Deviation,
    dump_project_config,
    get_profile,
    load_project_config,
)
from pcb_automation.governance.deviations import (  # noqa: E402
    clearance_gaps,
    collect_deviations,
    preferred_widths,
)
from pcb_automation.rag.knowledge_engine import EMBED_MODEL  # noqa: E402

DESIGN = ROOT / "examples" / "sample_design_input.json"


class GovernanceTests(unittest.TestCase):
    def test_only_jlcpcb_locks_published_limits(self) -> None:
        jlc = get_profile("jlcpcb_4l_standard")
        pcbway = get_profile("pcbway_2l_industrial")
        euro = get_profile("eurocircuits_6l_high_speed")
        assert jlc is not None and pcbway is not None and euro is not None
        self.assertEqual(jlc.min_trace_mm, 0.09)
        self.assertEqual(jlc.min_clearance_mm, 0.09)
        self.assertEqual(jlc.inner_copper_oz, 0.5)
        self.assertEqual(jlc.layer_count, 4)
        self.assertIsNone(jlc.via_diameter_mm)
        self.assertTrue(jlc.lock_process)
        self.assertEqual(pcbway.layer_count, 2)
        self.assertEqual(pcbway.copper_oz, 2.0)
        self.assertIsNone(pcbway.min_trace_mm)
        self.assertIsNone(pcbway.via_diameter_mm)
        self.assertFalse(pcbway.lock_process)
        self.assertEqual(euro.layer_count, 6)
        self.assertIsNone(euro.copper_oz)
        self.assertIsNone(euro.er)
        self.assertIsNone(euro.dielectric_height_mm)
        self.assertIsNone(euro.min_trace_mm)

    def test_project_config_round_trip(self) -> None:
        design = json.loads(DESIGN.read_text(encoding="utf-8"))
        text = dump_project_config(
            design, designer="Ada", revision="A", team_profile="jlcpcb_4l_standard"
        )
        loaded = load_project_config(text)
        self.assertEqual(loaded.designer, "Ada")
        self.assertEqual(loaded.revision, "A")
        self.assertEqual(loaded.team_profile, "jlcpcb_4l_standard")
        self.assertEqual(loaded.design["pcb_type"], design["pcb_type"])
        bare = load_project_config(json.dumps(design))
        self.assertEqual(bare.designer, "")
        self.assertEqual(bare.design["project_name"], design["project_name"])

    def test_forced_layers_and_tighter_clearance_are_deviations(self) -> None:
        design = load_design_input(DESIGN)
        result = evaluate(design)
        profile = get_profile("jlcpcb_4l_standard")
        matched = collect_deviations(
            profile=profile,
            force_layers=True,
            layer_count=4,
            copper_oz=1.0,
            inner_copper_oz=0.5,
            min_trace=0.09,
            min_clearance=0.09,
            baseline_gaps=clearance_gaps(result.ruleset),
            baseline_widths=preferred_widths(result.ruleset),
            edited_rules=None,
        )
        self.assertEqual(matched, [])
        forced = collect_deviations(
            profile=None,
            force_layers=True,
            layer_count=6,
            copper_oz=1.0,
            inner_copper_oz=None,
            min_trace=None,
            min_clearance=None,
            baseline_gaps={},
            baseline_widths={},
            edited_rules=None,
        )
        self.assertEqual(forced[0].code, "forced_layer_count")
        gaps = clearance_gaps(result.ruleset)
        name = next(iter(gaps))
        edited = [{"kind": "Clearance", "name": name, "gap": gaps[name] - 1.0}]
        tighter = collect_deviations(
            profile=None,
            force_layers=False,
            layer_count=None,
            copper_oz=None,
            inner_copper_oz=None,
            min_trace=None,
            min_clearance=None,
            baseline_gaps=gaps,
            baseline_widths={},
            edited_rules=edited,
        )
        self.assertEqual(tighter[0].code, "clearance_reduced")

    def test_signoff_records_the_deviation_and_kpis_quote_the_engine(self) -> None:
        design = load_design_input(DESIGN)
        result = evaluate(design)
        cards = {item.label: item.value for item in kpi_cards(result)}
        self.assertEqual(cards["Layers"], "4")
        self.assertIn("2.5", cards["HV-LV clearance"])
        signoff = build_signoff(
            design,
            result,
            [Deviation("clearance_reduced", "Mains clearance is 1.5. The calculated value is 2.5.")],
            designer="Ada",
            revision="B",
        )
        self.assertIn("## Designer-approved deviations", signoff.markdown)
        self.assertIn("1.5", signoff.markdown)
        self.assertIn("IPC-2221C", signoff.markdown)
        self.assertIn("(version 1)", signoff.kicad_dru)
        self.assertIn("<!DOCTYPE html>", signoff.html)
        self.assertTrue(signoff.pdf.startswith(b"%PDF-1.4"))
        self.assertEqual(EMBED_MODEL, "gemini-embedding-001")


if __name__ == "__main__":
    unittest.main()
