"""Ingestion pipeline: file -> pages -> casillas (ledger) + scrubbed chunks (SQLite + Qdrant)."""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from src.adapters.base import DeclarationAdapter
from src.ingestion.casilla_parser import mask_section, section_slug
from src.ingestion.embedder import Embedder, embed_batched
from src.ingestion.pdf_extractor import extract_pages, extract_positions, sha256_file
from src.ingestion.pii_scrubber import scrub
from src.ingestion.positional_parser import UNNAMED
from src.storage.qdrant_store import QdrantStore
from src.storage.sqlite_db import ChunkRow, Ledger

_CODE = re.compile(r"\[(\d{4})\]|,\d{2}-?[ \t]+(\d{3,4})[ \t]*$", re.MULTILINE)


@dataclass
class IngestReport:
    ingested: list[str] = field(default_factory=list)
    skipped_unchanged: list[str] = field(default_factory=list)
    skipped_unrecognized: list[str] = field(default_factory=list)
    would_ingest: list[str] = field(default_factory=list)
    vectors_indexed: int = 0
    pii_masked: int = 0
    warnings: list[str] = field(default_factory=list)
    relabelled: int = 0
    sections_masked: int = 0


def _stored_name(name: str) -> str:
    """File name as kept in the ledger: identifiers masked (AEAT download names can carry the NIF)."""
    res = scrub(name.replace("_", " "))
    return res.text.replace(" ", "_") if res.total else name


def discover(paths: Iterable[Path], extensions: Iterable[str]) -> list[Path]:
    exts = {e.lower() for e in extensions}
    files: list[Path] = []
    for p in paths:
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.suffix.lower() in exts)
        elif p.is_file() and p.suffix.lower() in exts:
            files.append(p)
    return files


def build_chunks(
    pages: list[str], tax_year: int, source_file: str, sha: str, max_chars: int
) -> tuple[list[ChunkRow], int]:
    """Split pages into heading-delimited blocks; PII is masked before text is stored."""
    chunks: list[ChunkRow] = []
    masked = 0
    for page_no, page in enumerate(pages, start=1):
        blocks: list[tuple[str, list[str]]] = [("general", [])]
        for line in page.splitlines():
            s = line.strip()
            if s and s == s.upper() and sum(c.isalpha() for c in s) >= 4 and not re.search(r"\d{4}", s) \
                    and not s.startswith(("*", "-", "=")):
                blocks.append((section_slug(s), [s]))
            elif s:
                blocks[-1][1].append(s)
        for section, lines in blocks:
            buf: list[str] = []
            size = 0
            parts: list[list[str]] = []
            for ln in lines:
                if size + len(ln) > max_chars and buf:
                    parts.append(buf)
                    buf, size = [], 0
                buf.append(ln)
                size += len(ln) + 1
            if buf:
                parts.append(buf)
            for i, part in enumerate(parts):
                raw = "\n".join(part)
                if len(raw) < 20:
                    continue
                res = scrub(raw)
                masked += res.total
                cid = hashlib.sha1(f"{sha}:{page_no}:{section}:{i}".encode()).hexdigest()[:20]
                chunks.append(
                    ChunkRow(
                        chunk_id=cid, filing_id=0, tax_year=tax_year, source_file=source_file,
                        page=page_no, section=section,
                        casillas=tuple(dict.fromkeys(a or b for a, b in _CODE.findall(raw))), text=res.text,
                    )
                )
    return chunks, masked


def index_pending(
    ledger: Ledger, store: QdrantStore | None, embedder: Embedder | None, batch_size: int
) -> int:
    """Embed + upsert chunks not yet in Qdrant. Returns count (0 if Qdrant unavailable)."""
    if store is None or embedder is None or not store.available():
        return 0
    pending = ledger.unindexed_chunks()
    done = 0
    for i in range(0, len(pending), batch_size):
        batch = pending[i : i + batch_size]
        store.upsert(batch, embed_batched(embedder, [c.text for c in batch], batch_size))
        ledger.mark_indexed(c.chunk_id for c in batch)
        done += len(batch)
    return done


def ingest_paths(
    paths: Iterable[Path],
    ledger: Ledger,
    adapter: DeclarationAdapter,
    *,
    extensions: Iterable[str] = (".pdf", ".txt"),
    max_chars: int = 1200,
    store: QdrantStore | None = None,
    embedder: Embedder | None = None,
    batch_size: int = 16,
    dry_run: bool = False,
    relabel: bool = False,
) -> IngestReport:
    rep = IngestReport()
    for f in discover(paths, extensions):
        sha = sha256_file(f)
        if ledger.has_sha(sha):
            if relabel and not dry_run:
                known = adapter.parse(extract_pages(f), lambda f=f: extract_positions(f))
                if known:
                    rep.relabelled += ledger.relabel(sha, known.records, UNNAMED)
            rep.skipped_unchanged.append(f.name)
            continue
        try:
            pages = extract_pages(f)
            parsed = adapter.parse(pages, lambda f=f: extract_positions(f))
        except Exception as exc:
            rep.warnings.append(f"{f.name}: extraction failed ({type(exc).__name__}: {exc})")
            rep.skipped_unrecognized.append(f.name)
            continue
        if parsed is None or not parsed.records:
            rep.skipped_unrecognized.append(f.name)
            if not any(p.strip() for p in pages):
                why = "no extractable text (scanned PDF?)"
            elif parsed is None:
                why = "'Modelo 100' / 'EJERCICIO <year>' header not found on page 1"
            else:
                why = "header found, but no casilla lines matched"
            rep.warnings.append(f"{f.name}: not a recognised {adapter.name} filing: {why} (try `make inspect`)")
            continue
        if parsed.conflicts:
            rep.warnings.append(
                f"{f.name}: {len(parsed.conflicts)} casilla(s) repeat with different values and were "
                f"omitted: {', '.join(parsed.conflicts)}"
            )
        if parsed.unmatched:
            rep.warnings.append(
                f"{f.name}: {parsed.unmatched} amount(s) could not be assigned to a single casilla and were omitted"
            )
        if dry_run:
            rep.would_ingest.append(f"{f.name} (year {parsed.header.tax_year}, "
                                    f"{len(parsed.records)} casillas)")
            continue
        chunks, masked = build_chunks(pages, parsed.header.tax_year, _stored_name(f.name), sha, max_chars)
        ledger.add_filing(
            tax_year=parsed.header.tax_year, filing_type=parsed.header.filing_type,
            source_file=_stored_name(f.name), sha256=sha, adapter=adapter.name, records=parsed.records,
            chunks=chunks,
        )
        rep.ingested.append(f.name)
        rep.pii_masked += masked
    if not dry_run:
        # rows written before headings were masked; marked for re-indexing
        rep.sections_masked = ledger.rewrite_sections(mask_section)
        rep.vectors_indexed = index_pending(ledger, store, embedder, batch_size)
        if store is not None and rep.vectors_indexed == 0 and ledger.unindexed_chunks():
            rep.warnings.append("Qdrant unreachable: vector indexing deferred (run `make up`, then re-run ingest)")
    return rep
