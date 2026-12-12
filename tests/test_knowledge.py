"""Knowledge-base chunking and hash skip do not call an embedding API."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.rag import NO_RECORD, KnowledgeBase, MemoryStore, format_passages  # noqa: E402
from pcb_automation.rag.knowledge_engine import (  # noqa: E402
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    EMBED_BATCH,
    _embed_in_batches,
    chunk_text,
    sha256_file,
)


class KnowledgeTests(unittest.TestCase):
    def test_embedding_requests_stay_within_the_batch_limit(self) -> None:
        seen: list[int] = []

        def embed(batch: list[str]) -> list[list[float]]:
            seen.append(len(batch))
            return [[1.0] for _ in batch]

        texts = [str(index) for index in range(250)]
        vectors = _embed_in_batches(texts, embed)
        self.assertEqual(seen, [EMBED_BATCH, EMBED_BATCH, 50])
        self.assertEqual(len(vectors), 250)
        self.assertLessEqual(max(seen), 100)

    def test_rate_limit_waits_between_batches_and_retries(self) -> None:
        pauses: list[float] = []
        calls = {"n": 0}

        def embed(batch: list[str]) -> list[list[float]]:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("429 RESOURCE_EXHAUSTED. Please retry in 2.3s.")
            return [[1.0] for _ in batch]

        texts = [str(index) for index in range(150)]
        vectors = _embed_in_batches(
            texts,
            embed,
            pause=lambda seconds: pauses.append(seconds),
            attempts=3,
        )
        self.assertEqual(len(vectors), 150)
        self.assertGreaterEqual(pauses[0], 2.3)
        self.assertAlmostEqual(pauses[-1], 61.0)

    def test_chunks_overlap_by_about_150_characters(self) -> None:
        text = "abcde " * 300
        chunks = chunk_text(text, CHUNK_SIZE, CHUNK_OVERLAP)
        self.assertGreater(len(chunks), 1)
        self.assertLessEqual(len(chunks[0]), CHUNK_SIZE)
        self.assertTrue(chunks[1].startswith(chunks[0][CHUNK_SIZE - CHUNK_OVERLAP :]))

    def test_unchanged_file_is_not_embedded_again(self) -> None:
        calls: list[int] = []

        def embed(texts: list[str]) -> list[list[float]]:
            calls.append(len(texts))
            return [[float(len(item)), 1.0] for item in texts]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            note = root / "usb-note.txt"
            note.write_text("Keep the USB pair over a continuous ground plane. " * 5, encoding="utf-8")
            base = KnowledgeBase(root, store=MemoryStore(), embedder=embed)
            first = base.update_index()
            second = base.update_index()
            self.assertEqual(first.indexed, ["usb-note.txt"])
            self.assertEqual(second.skipped, ["usb-note.txt"])
            self.assertEqual(len(calls), 1)
            found = base.search("ground plane")
            self.assertEqual(found[0].source, "usb-note.txt")
            self.assertEqual(found[0].page, 1)
            self.assertIn("[Source: usb-note.txt, Page: 1]", format_passages(found))
            self.assertEqual(sha256_file(note), found[0].file_hash)

    def test_missing_record_sentence_is_stable(self) -> None:
        self.assertIn("uploaded documents", NO_RECORD)


if __name__ == "__main__":
    unittest.main()
