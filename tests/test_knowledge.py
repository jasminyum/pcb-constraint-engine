"""Knowledge-base chunking and hash skip do not call an embedding API."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pcb_automation.rag import NO_RECORD, KnowledgeBase, MemoryStore, format_passages  # noqa: E402
from pcb_automation.rag import KnowledgeError  # noqa: E402
from pcb_automation.rag.knowledge_engine import (  # noqa: E402
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    EMBED_BATCH,
    QUOTA_WAIT_MESSAGE,
    QUOTA_WAIT_S,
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
        notices: list[str] = []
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
            on_status=notices.append,
        )
        self.assertEqual(len(vectors), 150)
        self.assertEqual(pauses[0], QUOTA_WAIT_S)
        self.assertEqual(pauses[-1], QUOTA_WAIT_S)
        self.assertEqual(notices, [QUOTA_WAIT_MESSAGE])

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

    def test_a_later_file_failure_keeps_the_saved_file(self) -> None:
        def embed(texts: list[str]) -> list[list[float]]:
            if any("STOP" in item for item in texts):
                raise KnowledgeError("quota")
            return [[1.0] for _ in texts]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a-note.txt").write_text("Keep the ground plane continuous.", encoding="utf-8")
            (root / "b-note.txt").write_text("STOP this file.", encoding="utf-8")
            base = KnowledgeBase(root, store=MemoryStore(), embedder=embed)
            with self.assertRaises(KnowledgeError):
                base.update_index()
            stored = {name for name, _count in base.inventory()}
            self.assertEqual(stored, {"a-note.txt"})

    def test_token_budget_waits_before_the_next_batch(self) -> None:
        pauses: list[float] = []

        def embed(batch: list[str]) -> list[list[float]]:
            return [[1.0] for _ in batch]

        texts = ["x" * 40_000, "y" * 40_000, "z" * 40_000]
        _embed_in_batches(texts, embed, pause=lambda seconds: pauses.append(seconds))
        self.assertEqual(pauses, [QUOTA_WAIT_S])

    def test_missing_record_sentence_is_stable(self) -> None:
        self.assertIn("uploaded documents", NO_RECORD)


if __name__ == "__main__":
    unittest.main()
