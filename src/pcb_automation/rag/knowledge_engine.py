"""Local notes for the design assistant.

Chunks come from ``knowledge_base/``. Embeddings use the google-genai client
when an API key is present. The index stores a SHA-256 of each file and skips
a file whose hash is already stored. ``evaluate`` is not called from here.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

CHUNK_SIZE = 800
CHUNK_OVERLAP = 150
CHUNK_MAX = 1000
TOP_K = 6
PER_SOURCE = 2
EMBED_MODEL = "gemini-embedding-001"
EMBED_BATCH = 100
TOKEN_BUDGET = 25_000
REQUEST_BUDGET = 100
QUOTA_WAIT_S = 60.0
QUOTA_WAIT_MESSAGE = "API minute quota is full. Waiting 60 seconds, then continuing..."
_EMBED_ATTEMPTS = 8
NO_RECORD = "No direct record of this topic was found in the uploaded documents."
_SUPPORTED = {".pdf", ".md", ".txt"}

Embedder = Callable[[list[str]], list[list[float]]]


class KnowledgeError(ValueError):
    """A knowledge-base file or embedding request could not be completed."""


@dataclass(frozen=True)
class Passage:
    source: str
    page: int
    text: str
    file_hash: str


@dataclass
class IndexReport:
    indexed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def summary(self) -> str:
        indexed = ", ".join(self.indexed) if self.indexed else "none"
        skipped = ", ".join(self.skipped) if self.skipped else "none"
        return f"Indexed: {indexed}. Unchanged: {skipped}."


class PassageStore(Protocol):
    def hashes(self) -> dict[str, str]:
        """Map a file name to the hash stored for its chunks."""

    def replace(self, source: str, rows: list[tuple[Passage, list[float]]]) -> None:
        """Drop stored chunks for ``source`` and write ``rows``."""

    def nearest(self, vector: list[float], limit: int) -> list[Passage]:
        """Return the closest stored passages."""

    def all_rows(self) -> list[tuple[Passage, list[float]]]:
        """Return every stored passage and its embedding."""

    def clear(self) -> None:
        """Remove every stored passage."""


class MemoryStore:
    """In-process index used by tests and when chromadb is not installed."""

    def __init__(self) -> None:
        self._rows: list[tuple[Passage, list[float]]] = []

    def hashes(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for passage, _vector in self._rows:
            found[passage.source] = passage.file_hash
        return found

    def replace(self, source: str, rows: list[tuple[Passage, list[float]]]) -> None:
        self._rows = [row for row in self._rows if row[0].source != source]
        self._rows.extend(rows)

    def nearest(self, vector: list[float], limit: int) -> list[Passage]:
        ranked = sorted(self._rows, key=lambda row: _cosine(vector, row[1]), reverse=True)
        return [passage for passage, _vector in ranked[:limit]]

    def all_rows(self) -> list[tuple[Passage, list[float]]]:
        return list(self._rows)

    def clear(self) -> None:
        self._rows = []


class JsonStore:
    """File-backed index used when chromadb is not installed."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._rows = self._load()

    def hashes(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for passage, _vector in self._rows:
            found[passage.source] = passage.file_hash
        return found

    def replace(self, source: str, rows: list[tuple[Passage, list[float]]]) -> None:
        self._rows = [row for row in self._rows if row[0].source != source]
        self._rows.extend(rows)
        self._save()

    def nearest(self, vector: list[float], limit: int) -> list[Passage]:
        ranked = sorted(self._rows, key=lambda row: _cosine(vector, row[1]), reverse=True)
        return [passage for passage, _vector in ranked[:limit]]

    def all_rows(self) -> list[tuple[Passage, list[float]]]:
        return list(self._rows)

    def clear(self) -> None:
        self._rows = []
        self._save()

    def _load(self) -> list[tuple[Passage, list[float]]]:
        if not self.path.is_file():
            return []
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        rows: list[tuple[Passage, list[float]]] = []
        for item in payload:
            rows.append(
                (
                    Passage(
                        source=item["source"],
                        page=int(item["page"]),
                        text=item["text"],
                        file_hash=item["file_hash"],
                    ),
                    [float(value) for value in item["vector"]],
                )
            )
        return rows

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [
            {
                "source": passage.source,
                "page": passage.page,
                "text": passage.text,
                "file_hash": passage.file_hash,
                "vector": vector,
            }
            for passage, vector in self._rows
        ]
        self.path.write_text(json.dumps(payload), encoding="utf-8")


class ChromaStore:
    """Persistent chromadb collection. Each chunk metadata holds the file hash."""

    def __init__(self, persist_dir: Path) -> None:
        try:
            import chromadb
        except ImportError as exc:
            raise KnowledgeError("Install chromadb to store the knowledge index.") from exc
        self._collection = chromadb.PersistentClient(path=str(persist_dir)).get_or_create_collection(
            name="hardware_notes",
            metadata={"hnsw:space": "cosine"},
        )

    def hashes(self) -> dict[str, str]:
        payload = self._collection.get(include=["metadatas"])
        found: dict[str, str] = {}
        for meta in payload.get("metadatas") or []:
            if meta and meta.get("source") and meta.get("file_hash"):
                found[str(meta["source"])] = str(meta["file_hash"])
        return found

    def replace(self, source: str, rows: list[tuple[Passage, list[float]]]) -> None:
        existing = self._collection.get(where={"source": source})
        ids = existing.get("ids") or []
        if ids:
            self._collection.delete(ids=ids)
        if not rows:
            return
        self._collection.add(
            ids=[f"{source}:{index}:{row[0].file_hash[:8]}" for index, row in enumerate(rows)],
            documents=[row[0].text for row in rows],
            embeddings=[row[1] for row in rows],
            metadatas=[
                {
                    "source": row[0].source,
                    "page": row[0].page,
                    "file_hash": row[0].file_hash,
                }
                for row in rows
            ],
        )

    def nearest(self, vector: list[float], limit: int) -> list[Passage]:
        if self._collection.count() == 0:
            return []
        found = self._collection.query(query_embeddings=[vector], n_results=limit)
        passages: list[Passage] = []
        documents = (found.get("documents") or [[]])[0]
        metadatas = (found.get("metadatas") or [[]])[0]
        for text, meta in zip(documents, metadatas):
            if not text or not meta:
                continue
            passages.append(
                Passage(
                    source=str(meta.get("source") or ""),
                    page=int(meta.get("page") or 1),
                    text=text,
                    file_hash=str(meta.get("file_hash") or ""),
                )
            )
        return passages

    def all_rows(self) -> list[tuple[Passage, list[float]]]:
        payload = self._collection.get(include=["documents", "metadatas", "embeddings"])
        documents = payload.get("documents") if payload.get("documents") is not None else []
        metadatas = payload.get("metadatas") if payload.get("metadatas") is not None else []
        embeddings = payload.get("embeddings") if payload.get("embeddings") is not None else []
        rows: list[tuple[Passage, list[float]]] = []
        for text, meta, vector in zip(documents, metadatas, embeddings):
            if not text or not meta:
                continue
            values = [float(item) for item in (list(vector) if vector is not None else [])]
            rows.append(
                (
                    Passage(
                        source=str(meta.get("source") or ""),
                        page=int(meta.get("page") or 1),
                        text=text,
                        file_hash=str(meta.get("file_hash") or ""),
                    ),
                    values,
                )
            )
        return rows

    def clear(self) -> None:
        existing = self._collection.get()
        ids = existing.get("ids") or []
        if ids:
            self._collection.delete(ids=ids)


class KnowledgeBase:
    def __init__(
        self,
        root: Path,
        persist_dir: Path | None = None,
        store: PassageStore | None = None,
        embedder: Embedder | None = None,
    ) -> None:
        self.root = root
        self.embedder = embedder
        if store is not None:
            self.store = store
        else:
            directory = persist_dir or Path("chroma_db")
            try:
                self.store = ChromaStore(directory)
            except KnowledgeError:
                self.store = JsonStore(directory / "passages.json")

    def update_index(
        self,
        api_key: str = "",
        force: bool = False,
        on_status: Callable[[str], None] | None = None,
    ) -> IndexReport:
        """Index each file and store its vectors before the next file starts."""
        self.root.mkdir(parents=True, exist_ok=True)
        report = IndexReport()
        stored = {} if force else self.store.hashes()
        embedder = self.embedder or (
            lambda texts: embed_passages(texts, api_key, on_status=on_status)
        )
        for path in sorted(self.root.iterdir()):
            if not path.is_file() or path.suffix.lower() not in _SUPPORTED:
                continue
            digest = sha256_file(path)
            if stored.get(path.name) == digest:
                report.skipped.append(path.name)
                continue
            passages = passages_for_file(path, digest)
            vectors = embedder([item.text for item in passages]) if passages else []
            if len(vectors) != len(passages):
                raise KnowledgeError(f"Embedding count does not match the chunks of {path.name}.")
            self.store.replace(path.name, list(zip(passages, vectors)))
            report.indexed.append(path.name)
        return report

    def inventory(self) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for passage, _vector in self.store.all_rows():
            counts[passage.source] = counts.get(passage.source, 0) + 1
        return sorted(counts.items())

    def clear_index(self) -> None:
        self.store.clear()

    def search(
        self,
        question: str,
        api_key: str = "",
        limit: int = TOP_K,
        design_terms: list[str] | None = None,
    ) -> list[Passage]:
        embedder = self.embedder or (lambda texts: embed_passages(texts, api_key))
        terms = [term.strip() for term in (design_terms or []) if term and str(term).strip()]
        expanded = question if not terms else f"{question} {' '.join(terms[:8])}"
        vectors = embedder([expanded])
        if not vectors:
            return []
        return rank_passages(self.store.all_rows(), vectors[0], question, terms, limit)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split notes on paragraph and sentence boundaries.

    A single block with no paragraph break keeps the character window used by
    the overlap test. Packed chunks stay within about 800–1000 characters.
    """
    body = text.replace("\r\n", "\n").strip()
    if not body:
        return []
    if "\n\n" not in body and "\n" not in body:
        return _windows(" ".join(body.split()), size, overlap)
    units = _sentence_units(body)
    if not units:
        return []
    return _pack_units(units, size, overlap)


def passages_for_file(path: Path, file_hash: str) -> list[Passage]:
    found: list[Passage] = []
    for page, text in read_pages(path):
        for piece in chunk_text(text):
            label = f"[Document: {path.name} | Page: {page}]"
            found.append(
                Passage(source=path.name, page=page, text=f"{label}\n{piece}", file_hash=file_hash)
            )
    return found


_TECH_TERMS = frozenset(
    {
        "gate",
        "inductance",
        "dv/dt",
        "di/dt",
        "creepage",
        "kelvin",
        "clearance",
        "layer",
        "switching",
        "decoupling",
    }
)
_TOKEN = re.compile(r"[a-z0-9][a-z0-9/+.-]{1,}", re.IGNORECASE)


def rank_passages(
    rows: list[tuple[Passage, list[float]]],
    vector: list[float],
    question: str,
    design_terms: list[str] | None = None,
    limit: int = TOP_K,
) -> list[Passage]:
    """Rank chunks with cosine similarity, BM25, and a per-source pool."""
    usable = [(passage, embedding) for passage, embedding in rows if passage.source.lower() != "readme.txt"]
    if not usable or limit <= 0:
        return []
    by_source: dict[str, list[tuple[Passage, float]]] = {}
    for passage, embedding in usable:
        cosine = _cosine(vector, embedding)
        by_source.setdefault(passage.source, []).append((passage, cosine))
    pool: list[tuple[Passage, float]] = []
    seen: set[tuple[str, int, str]] = set()
    for items in by_source.values():
        items.sort(key=lambda item: item[1], reverse=True)
        for item in items[:PER_SOURCE]:
            _add_candidate(pool, seen, item)
    flat = sorted((item for items in by_source.values() for item in items), key=lambda item: item[1], reverse=True)
    for item in flat[: max(limit * 4, 12)]:
        _add_candidate(pool, seen, item)
    if not pool:
        return []
    query_weights = _query_weights(question, design_terms or [])
    documents = [_tokens(item[0].text) for item in pool]
    lexical = _bm25(query_weights, documents)
    peak = max(lexical) if lexical else 0.0
    question_terms = set(_tokens(question))
    ranked: list[tuple[Passage, float]] = []
    for (passage, cosine), score in zip(pool, lexical):
        lexical_norm = score / peak if peak else 0.0
        boost = 0.04 * sum(1 for term in _TECH_TERMS if term in question_terms and term in passage.text.lower())
        hint = _source_hint(question, passage.source)
        hybrid = 0.72 * max(cosine, 0.0) + 0.28 * lexical_norm + boost + hint
        ranked.append((passage, hybrid))
    return _diverse(ranked, limit)


def _windows(body: str, size: int, overlap: int) -> list[str]:
    if not body:
        return []
    if len(body) <= size:
        return [body]
    step = max(1, size - overlap)
    chunks: list[str] = []
    start = 0
    while start < len(body):
        chunks.append(body[start : start + size])
        if start + size >= len(body):
            break
        start += step
    return chunks


def _sentence_units(text: str) -> list[str]:
    units: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        cleaned = " ".join(block.split())
        if not cleaned:
            continue
        if len(cleaned) <= CHUNK_MAX:
            units.append(cleaned)
            continue
        parts = re.split(r"(?<=[.!?])\s+", cleaned)
        units.extend(part for part in parts if part)
    return units


def _pack_units(units: list[str], size: int, overlap: int) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    pieces: list[str] = []
    for unit in units:
        if len(unit) <= CHUNK_MAX:
            pieces.append(unit)
        else:
            pieces.extend(_windows(unit, size, overlap))
    for piece in pieces:
        extra = len(piece) if not current else len(piece) + 1
        if current and current_len + extra > CHUNK_MAX and current_len >= size:
            chunks.append(" ".join(current))
            current = _overlap_units(current, overlap)
            current_len = sum(len(item) + 1 for item in current)
            extra = len(piece) if not current else len(piece) + 1
        current.append(piece)
        current_len += extra
    if current:
        chunks.append(" ".join(current))
    return [chunk for chunk in chunks if chunk.strip()]


def _overlap_units(units: list[str], overlap: int) -> list[str]:
    kept: list[str] = []
    total = 0
    for unit in reversed(units):
        if kept and total >= overlap:
            break
        kept.append(unit)
        total += len(unit) + 1
    kept.reverse()
    return kept


def _add_candidate(
    pool: list[tuple[Passage, float]],
    seen: set[tuple[str, int, str]],
    item: tuple[Passage, float],
) -> None:
    key = (item[0].source, item[0].page, item[0].text[:80])
    if key in seen:
        return
    seen.add(key)
    pool.append(item)


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN.findall(text)]


def _query_weights(question: str, design_terms: list[str]) -> dict[str, float]:
    weights: dict[str, float] = {}
    for token in _tokens(question):
        weights[token] = weights.get(token, 0.0) + 1.0
    for term in design_terms:
        for token in _tokens(term):
            weights[token] = weights.get(token, 0.0) + 0.35
    return weights


def _bm25(query_weights: dict[str, float], documents: list[list[str]]) -> list[float]:
    if not documents or not query_weights:
        return [0.0 for _ in documents]
    k1 = 1.2
    b = 0.75
    count = len(documents)
    average = sum(len(document) for document in documents) / count or 1.0
    document_frequency: dict[str, int] = {}
    for document in documents:
        for term in set(document):
            document_frequency[term] = document_frequency.get(term, 0) + 1
    scores: list[float] = []
    for document in documents:
        frequency: dict[str, int] = {}
        for term in document:
            frequency[term] = frequency.get(term, 0) + 1
        length = len(document) or 1
        score = 0.0
        for term, weight in query_weights.items():
            seen = frequency.get(term)
            if not seen:
                continue
            df = document_frequency.get(term, 0)
            idf = math.log(1 + (count - df + 0.5) / (df + 0.5))
            numerator = seen * (k1 + 1)
            denominator = seen + k1 * (1 - b + b * length / average)
            score += idf * numerator / denominator * weight
        scores.append(score)
    return scores


def _source_hint(question: str, source: str) -> float:
    words = re.findall(r"[a-z0-9]{4,}", Path(source).stem.lower().replace("_", " ").replace("-", " "))
    text = question.lower()
    return 0.25 if any(word in text for word in words) else 0.0


def _diverse(ranked: list[tuple[Passage, float]], limit: int) -> list[Passage]:
    remaining = list(ranked)
    chosen: list[Passage] = []
    while remaining and len(chosen) < limit:
        best_index = 0
        best_value = -1e9
        for index, (passage, score) in enumerate(remaining):
            repeats = sum(1 for item in chosen if item.source == passage.source)
            value = score - 0.15 * repeats
            if value > best_value:
                best_value = value
                best_index = index
        chosen.append(remaining.pop(best_index)[0])
    return chosen


def read_pages(path: Path) -> list[tuple[int, str]]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _pdf_pages(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    return [(1, text)]


def document_excerpt(root: Path, filename: str, max_chars: int = 7000) -> str:
    """Return the opening pages of one file, with source labels."""
    path = root / Path(filename).name
    if not path.is_file() or path.suffix.lower() not in _SUPPORTED:
        return ""
    blocks: list[str] = []
    total = 0
    for page, text in read_pages(path):
        body = " ".join(text.split())
        if not body:
            continue
        block = f"[Source: {path.name}, Page: {page}]\n{body}"
        if blocks and total + len(block) > max_chars:
            break
        blocks.append(block)
        total += len(block)
    return "\n\n".join(blocks)


def format_passages(passages: list[Passage]) -> str:
    if not passages:
        return ""
    blocks = []
    for item in passages:
        blocks.append(f"[Source: {item.source}, Page: {item.page}]\n{item.text}")
    return "\n\n".join(blocks)


def embed_passages(
    texts: list[str],
    api_key: str,
    on_status: Callable[[str], None] | None = None,
) -> list[list[float]]:
    if not texts:
        return []
    if not api_key.strip():
        raise KnowledgeError("Enter a GEMINI_API_KEY to index documents.")
    return _gemini_embeddings(texts, api_key.strip(), on_status=on_status)


def _pdf_pages(path: Path) -> list[tuple[int, str]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise KnowledgeError("Install pypdf to read PDF notes.") from exc
    reader = PdfReader(str(path))
    pages: list[tuple[int, str]] = []
    for index, page in enumerate(reader.pages, start=1):
        pages.append((index, page.extract_text() or ""))
    return pages


def _gemini_embeddings(
    texts: list[str],
    api_key: str,
    on_status: Callable[[str], None] | None = None,
) -> list[list[float]]:
    try:
        from google import genai
    except ImportError as exc:
        raise KnowledgeError("Install google-genai to embed knowledge-base notes.") from exc
    client = genai.Client(api_key=api_key)

    def embed_batch(batch: list[str]) -> list[list[float]]:
        response = client.models.embed_content(model=EMBED_MODEL, contents=batch)
        return _vectors(response)

    return _embed_in_batches(
        texts,
        embed_batch,
        pause=time.sleep,
        attempts=_EMBED_ATTEMPTS,
        on_status=on_status,
    )


def _embed_in_batches(
    texts: list[str],
    embed_batch,
    *,
    pause=None,
    attempts: int = 1,
    on_status: Callable[[str], None] | None = None,
) -> list[list[float]]:
    vectors: list[list[float]] = []
    budget = _MinuteBudget()
    for batch in _iter_batches(texts):
        _reserve_budget(budget, batch, pause)
        vectors.extend(_embed_with_retries(embed_batch, batch, attempts, pause, on_status, budget))
    if len(vectors) != len(texts):
        raise KnowledgeError("Gemini returned a different number of embeddings than passages.")
    return vectors


def _embed_with_retries(embed_batch, batch, attempts: int, pause, on_status, budget: "_MinuteBudget"):
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            vectors = embed_batch(batch)
        except Exception as exc:
            last = exc
            if not _is_rate_limit(exc) or attempt + 1 == attempts:
                if isinstance(exc, KnowledgeError):
                    raise
                raise KnowledgeError(f"Gemini embedding failed: {exc}") from exc
            if on_status is not None:
                on_status(QUOTA_WAIT_MESSAGE)
            if pause is not None:
                pause(QUOTA_WAIT_S)
            budget.reset()
            continue
        budget.add(_batch_tokens(batch), len(batch))
        return vectors
    raise KnowledgeError(f"Gemini embedding failed: {last}")


def _iter_batches(texts: list[str]):
    batch: list[str] = []
    tokens = 0
    for text in texts:
        cost = _approx_tokens(text)
        over_count = len(batch) >= EMBED_BATCH
        over_tokens = tokens + cost > TOKEN_BUDGET
        if batch and (over_count or over_tokens):
            yield batch
            batch = []
            tokens = 0
        batch.append(text)
        tokens += cost
    if batch:
        yield batch


def _reserve_budget(budget: "_MinuteBudget", batch: list[str], pause) -> None:
    tokens = _batch_tokens(batch)
    requests = len(batch)
    if budget.tokens == 0 and budget.requests == 0:
        return
    if budget.tokens + tokens > TOKEN_BUDGET or budget.requests + requests > REQUEST_BUDGET:
        if pause is not None:
            pause(QUOTA_WAIT_S)
        budget.reset()


class _MinuteBudget:
    def __init__(self) -> None:
        self.tokens = 0
        self.requests = 0

    def add(self, tokens: int, requests: int) -> None:
        self.tokens += tokens
        self.requests += requests

    def reset(self) -> None:
        self.tokens = 0
        self.requests = 0


def _approx_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _batch_tokens(batch: list[str]) -> int:
    return sum(_approx_tokens(text) for text in batch)


def _is_rate_limit(exc: Exception) -> bool:
    text = str(exc)
    return "429" in text or "RESOURCE_EXHAUSTED" in text


def _vectors(response) -> list[list[float]]:
    embeddings = getattr(response, "embeddings", None) or []
    vectors: list[list[float]] = []
    for item in embeddings:
        values = getattr(item, "values", None)
        if values is None and isinstance(item, dict):
            values = item.get("values")
        if not values:
            raise KnowledgeError("Gemini returned an empty embedding.")
        vectors.append([float(value) for value in values])
    return vectors


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return -1.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return -1.0
    return dot / (left_norm * right_norm)
