"""Retrieval keeps a long paper from hiding a more relevant note."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.rag import KnowledgeBase, MemoryStore  # noqa: E402
from pcb_automation.rag.knowledge_engine import TOP_K, chunk_text, passages_for_file  # noqa: E402


def _embed(texts: list[str]) -> list[list[float]]:
    return [[1.0, 0.0] for _ in texts]


class RetrievalTests(unittest.TestCase):
    def test_paragraph_chunks_keep_the_sentence_and_name_the_document(self) -> None:
        sentence = "The kelvin source return is short."
        text = "Gate loop\n\n" + " ".join([sentence] * 40) + "\n\nCreepage stays on the slot."
        chunks = chunk_text(text)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 1000)
            if "return is" in chunk:
                self.assertIn(sentence, chunk)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gate-note.txt"
            path.write_text(text, encoding="utf-8")
            passages = passages_for_file(path, "abc")
        self.assertTrue(passages[0].text.startswith("[Document: gate-note.txt | Page: 1]"))

    def test_a_long_paper_does_not_hide_the_matching_note(self) -> None:
        heater = "\n\n".join(
            ["Heater relay layout uses a ground plane and ignores the switch. " * 12] * 8
        )
        kelvin = "\n\n".join(
            ["The kelvin gate return reduces inductance and dv/dt at the switch. " * 8] * 3
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "heater-layout.txt").write_text(heater, encoding="utf-8")
            (root / "kelvin-gate.txt").write_text(kelvin, encoding="utf-8")
            base = KnowledgeBase(root, store=MemoryStore(), embedder=_embed)
            base.update_index()
            found = base.search("kelvin gate inductance", design_terms=["DC_Link_HV", "Gate_Drive"])
            sources = {item.source for item in found}
            self.assertIn("kelvin-gate.txt", sources)
            self.assertLessEqual(len(found), TOP_K)
            self.assertEqual(found[0].source, "kelvin-gate.txt")
            self.assertGreaterEqual(len(base.inventory()), 2)
            base.clear_index()
            self.assertEqual(base.inventory(), [])

    def test_design_terms_are_added_to_the_embedding_query(self) -> None:
        seen: list[str] = []

        def embed(texts: list[str]) -> list[list[float]]:
            seen.extend(texts)
            return _embed(texts)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "clearance.txt").write_text("Functional clearance is not creepage.\n", encoding="utf-8")
            base = KnowledgeBase(root, store=MemoryStore(), embedder=embed)
            base.update_index()
            seen.clear()
            base.search("what clearance applies", design_terms=["Switching_Node"])
        self.assertTrue(seen)
        self.assertIn("Switching_Node", seen[0])


if __name__ == "__main__":
    unittest.main()
