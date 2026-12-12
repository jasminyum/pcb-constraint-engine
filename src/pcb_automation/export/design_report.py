"""Design-review report from engine decisions and the IEC comparison."""

from __future__ import annotations

from pcb_automation.advisor.dfm_analyzer import analyze_dfm
from pcb_automation.advisor.iec62368 import compare_mains_barrier
from pcb_automation.engine.design_input import DesignInput
from pcb_automation.engine.engine import EngineResult


def render_design_report(design: DesignInput, result: EngineResult) -> str:
    lines = ["# Design review report", "", f"Project: {design.project_name or '(unnamed)'}", ""]
    lines.append("## Decisions")
    lines.append("")
    if not result.decisions:
        lines.append("No decisions were recorded.")
    for item in result.decisions:
        lines.append(f"### {item.topic}")
        lines.append("")
        lines.append(f"Value: {item.value}")
        lines.append("")
        lines.append(item.summary)
        lines.append("")
        lines.append(f"Basis: {item.standard}")
        lines.append("")
    comparison = compare_mains_barrier(design, result)
    if comparison is not None:
        lines.append("## IEC 62368-1 comparison")
        lines.append("")
        lines.append(comparison.markdown())
        lines.append("")
    lines.append("## DFM notes")
    lines.append("")
    warnings = analyze_dfm(design, result)
    if not warnings:
        lines.append("No DFM notes.")
    for item in warnings:
        lines.append(f"- **{item.severity}: {item.title}.** {item.impact} {item.recommendation}")
    lines.append("")
    return "\n".join(lines)


def render_pdf(text: str) -> bytes:
    """A text-only PDF. Long lines wrap. En dashes become hyphens."""
    safe = _pdf_plain(text).encode("latin-1", errors="replace").decode("latin-1")
    pages = _pages(safe.splitlines() or [""])
    objects: list[bytes] = []

    def add(body: str) -> int:
        objects.append(body.encode("latin-1"))
        return len(objects)

    font_id = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    content_ids = []
    for page_lines in pages:
        stream = _stream(page_lines)
        content_ids.append(add(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"))
    page_ids = []
    for content_id in content_ids:
        page_ids.append(
            add(
                "<< /Type /Page /Parent PAGES /MediaBox [0 0 612 792] "
                f"/Contents {content_id} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>"
            )
        )
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    pages_id = add(f"<< /Type /Pages /Count {len(page_ids)} /Kids [{kids}] >>")
    catalog_id = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>")
    for index, body in enumerate(objects, start=1):
        objects[index - 1] = body.replace(b"/Parent PAGES", f"/Parent {pages_id} 0 R".encode("ascii"))
    return _assemble(catalog_id, objects)


# Helvetica 10 pt advances, in points. The line starts at x=48 on a 612 pt page.
_LINE_BUDGET = 500.0


def _pdf_plain(text: str) -> str:
    for dash in ("\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2212"):
        text = text.replace(dash, "-")
    return text


def _pages(lines: list[str], limit: int = 48) -> list[list[str]]:
    pages: list[list[str]] = []
    chunk: list[str] = []
    for line in lines:
        for piece in _wrap(line):
            chunk.append(piece)
            if len(chunk) >= limit:
                pages.append(chunk)
                chunk = []
    if chunk or not pages:
        pages.append(chunk)
    return pages


def _wrap(line: str) -> list[str]:
    if _measure(line) <= _LINE_BUDGET:
        return [line]
    rows: list[str] = []
    current = ""
    for word in line.split(" "):
        pieces = _break_token(word) if _measure(word) > _LINE_BUDGET else [word]
        for piece in pieces:
            candidate = piece if not current else f"{current} {piece}"
            if current and _measure(candidate) > _LINE_BUDGET:
                rows.append(current)
                current = piece
            else:
                current = candidate
    if current or not rows:
        rows.append(current)
    return rows


def _break_token(word: str) -> list[str]:
    parts: list[str] = []
    chunk = ""
    for char in word:
        trial = chunk + char
        if chunk and _measure(trial) > _LINE_BUDGET:
            parts.append(chunk)
            chunk = char
        else:
            chunk = trial
    if chunk:
        parts.append(chunk)
    return parts


def _measure(text: str) -> float:
    return sum(_advance(char) for char in text)


def _advance(char: str) -> float:
    if char == " ":
        return 2.78
    if char in "MW@#%&":
        return 8.0
    if char.isupper() or char.isdigit():
        return 6.6
    if char in "il.,'|":
        return 2.8
    return 5.2


def _stream(lines: list[str]) -> str:
    commands = ["BT", "/F1 10 Tf", "48 760 Td", "14 TL"]
    for line in lines:
        commands.append(f"({_pdf_text(line)}) Tj")
        commands.append("T*")
    commands.append("ET")
    return "\n".join(commands)


def _pdf_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _assemble(root_id: int, objects: list[bytes]) -> bytes:
    header = b"%PDF-1.4\n"
    chunks = [header]
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(sum(len(chunk) for chunk in chunks))
        chunks.append(f"{index} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref_at = sum(len(chunk) for chunk in chunks)
    xref = [f"xref\n0 {len(objects) + 1}\n", "0000000000 65535 f \n"]
    xref.extend(f"{offset:010d} 00000 n \n" for offset in offsets[1:])
    trailer = (
        f"trailer\n<< /Size {len(objects) + 1} /Root {root_id} 0 R >>\n"
        f"startxref\n{xref_at}\n%%EOF\n"
    )
    return b"".join(chunks) + "".join(xref).encode("ascii") + trailer.encode("ascii")
