"""IEC comparison, KiCad rules, and the design-review report quote engine output."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.advisor.dfm_analyzer import analyze_dfm  # noqa: E402
from pcb_automation.advisor.iec62368 import compare_mains_barrier  # noqa: E402
from pcb_automation.engine import evaluate, load_design_input  # noqa: E402
from pcb_automation.export import render_design_report, render_kicad_dru, render_pdf  # noqa: E402
from pcb_automation.ui.stackup_svg import render_stackup_svg  # noqa: E402

DESIGN = ROOT / "examples" / "sample_design_input.json"


class ExportTests(unittest.TestCase):
    def test_iec_table_is_separate_from_the_ipc_gap(self) -> None:
        design = load_design_input(DESIGN)
        result = evaluate(design)
        comparison = compare_mains_barrier(design, result)
        self.assertIsNotNone(comparison)
        assert comparison is not None
        self.assertEqual(comparison.rows[0].clearance_mm, 1.5)
        self.assertEqual(comparison.rows[0].creepage_mm, 2.5)
        self.assertEqual(comparison.rows[1].clearance_mm, 3.0)
        self.assertEqual(comparison.rows[1].creepage_mm, 5.0)
        self.assertAlmostEqual(comparison.ipc_gap_mm or 0, 2.5, places=2)
        self.assertIn("pollution degree 2", comparison.assumptions)

    def test_kicad_file_uses_millimetre_clearance(self) -> None:
        design = load_design_input(DESIGN)
        result = evaluate(design)
        text = render_kicad_dru(result.ruleset)
        self.assertTrue(text.startswith("(version 1)"))
        self.assertIn("(constraint clearance (min 2.5mm))", text)
        self.assertIn("Mains_HV", text)

    def test_inner_width_warning_and_review_report(self) -> None:
        design = load_design_input(DESIGN)
        result = evaluate(design)
        titles = [item.title for item in analyze_dfm(design, result)]
        self.assertIn("Inner trace is wider than 2.5 mm", titles)
        report = render_design_report(design, result)
        self.assertIn("IEC 62368-1 comparison", report)
        self.assertIn("Basis:", report)
        pdf = render_pdf(report)
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))

    def test_pdf_wraps_long_lines_and_replaces_en_dash(self) -> None:
        sentence = "keep the gate return tightly coupled " * 8
        pdf = render_pdf("Range 10\u201315 nH and 15\u201420 mm.\n" + sentence)
        self.assertIn(b"10-15 nH", pdf)
        self.assertIn(b"15-20 mm", pdf)
        self.assertNotIn(b"10?15", pdf)
        shows = [part for part in pdf.split(b") Tj") if b"keep the gate return" in part]
        self.assertGreater(len(shows), 1)
        self.assertTrue(all(sentence.strip().encode("latin-1") not in part for part in shows))

    def test_stackup_drawing_names_the_published_prepreg(self) -> None:
        design = load_design_input(DESIGN)
        result = evaluate(design)
        from pcb_automation.engine.vendors import JLCPCB_4L_7628

        svg = render_stackup_svg(result.ruleset.stackup, JLCPCB_4L_7628)
        self.assertIn("0.2104 mm", svg)
        self.assertIn("Er 4.4", svg)
        self.assertIn("GND", svg)


if __name__ == "__main__":
    unittest.main()
