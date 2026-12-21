"""Text extraction per page. PDFs via pypdf; .txt supports form-feed (\\f) page breaks."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TextItem:
    """One run of text with its origin on the page (PDF units, y grows upwards)."""

    x: float
    y: float
    text: str
    font: str


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def extract_pages(path: Path) -> list[str]:
    suffix = path.suffix.lower()
    if suffix == ".txt":
        text = path.read_text(encoding="utf-8")
        return [p for p in text.split("\f")] or [""]
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        return [(page.extract_text() or "") for page in reader.pages]
    raise ValueError(f"unsupported file type: {path.suffix}")


def extract_positions(path: Path) -> list[list[TextItem]]:
    """Positioned text per page; empty for anything but PDF."""
    if path.suffix.lower() != ".pdf":
        return []
    from pypdf import PdfReader

    out: list[list[TextItem]] = []
    for page in PdfReader(str(path)).pages:
        items: list[TextItem] = []

        def visit(text, cm, tm, font, size, items=items):
            if text.strip():
                x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                items.append(TextItem(x, y, text.strip(), str((font or {}).get("/BaseFont", ""))))

        page.extract_text(visitor_text=visit)
        out.append(items)
    return out
