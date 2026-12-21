"""Rebuild the ledger from the source files and compare it with the one in use.

The copy is built in a temporary folder next to the ledger (it holds real figures) and removed. The
report names years, box numbers and chart tables, never a value.
"""
from __future__ import annotations

import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from src.adapters import get_adapter
from src.config import Settings, load_declared
from src.ingestion.indexer import ingest_paths
from src.storage.sqlite_db import Ledger

Box = tuple[int, str]  # (year, casilla)


@dataclass
class Report:
    filings: int = 0
    boxes: int = 0
    rebuilt: int = 0
    only_current: list[Box] = field(default_factory=list)
    only_rebuilt: list[Box] = field(default_factory=list)
    differing: list[Box] = field(default_factory=list)
    chart_tables: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.boxes and self.rebuilt) and not (
            self.only_current or self.only_rebuilt or self.differing or self.chart_tables)

    def text(self) -> str:
        if not (self.boxes and self.rebuilt):
            return "nothing to compare: it needs a ledger (make ingest) and the source files"
        lines = [f"filings rebuilt: {self.filings}", f"boxes: {self.boxes} in use, {self.rebuilt} rebuilt"]
        for title, found in (("only in the ledger in use", self.only_current),
                             ("only in the rebuild", self.only_rebuilt), ("differ", self.differing)):
            if found:
                lines.append(f"{title}: {len(found)} -> " + ", ".join(f"{y} {box}" for y, box in found[:40]))
        if self.chart_tables:
            lines.append("chart data differs in: " + ", ".join(self.chart_tables))
        lines.append("OK: a rebuild gives the same figures" if self.ok else "DIFFERENT: see above")
        return "\n".join(lines)


def _facts(ledger: Ledger) -> dict[Box, tuple]:
    return {(year, box): (f.value, f.page, f.filing_type, f.filing_version, f.raw_label, f.source_file, f.section)
            for year in ledger.years() for box, f in ledger.facts_for_year(year).items()}


def _chart_rows(ledger: Ledger, adapter, no_sales: tuple[int, ...], out: Path) -> dict[str, list[str]]:
    from src.mcp_servers.tax_rag_server import TaxTools
    from src.viz.catalogue import load_charts
    from src.viz.export import export_metrics

    export_metrics(TaxTools(ledger, adapter, no_sales=no_sales), load_charts(), out, runs=[], dataset="real")
    db = sqlite3.connect(out)
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    rows = {t: sorted(map(repr, db.execute(f'SELECT * FROM "{t}"'))) for t in tables if t not in ("runs", "meta")}
    db.close()
    return rows


def verify_rebuild(settings: Settings) -> Report:
    if not settings.db_path.exists() or not settings.raw_pdfs.exists():
        return Report()
    adapter = get_adapter(settings.raw["adapter"], settings.aliases_path)
    no_sales = load_declared(settings.db_path.parent / "declared.yaml")
    with tempfile.TemporaryDirectory(dir=settings.db_path.parent, prefix="rebuild-") as tmp:
        current = Ledger(settings.db_path, migrate_on_open=False)
        fresh = Ledger(Path(tmp) / "ledger.db")
        try:
            done = ingest_paths([settings.raw_pdfs], fresh, adapter,
                                extensions=settings.ingestion["accepted_extensions"],
                                max_chars=settings.ingestion["chunk_max_chars"])
            a, b = _facts(current), _facts(fresh)
            report = Report(filings=len(done.ingested), boxes=len(a), rebuilt=len(b),
                            only_current=sorted(a.keys() - b.keys()), only_rebuilt=sorted(b.keys() - a.keys()),
                            differing=sorted(k for k in a.keys() & b.keys() if a[k] != b[k]))
            if a and b:
                x = _chart_rows(current, adapter, no_sales, Path(tmp) / "current.db")
                y = _chart_rows(fresh, adapter, no_sales, Path(tmp) / "rebuilt.db")
                report.chart_tables = sorted(t for t in x.keys() | y.keys() if x.get(t) != y.get(t))
        finally:
            current.close()
            fresh.close()
    return report
