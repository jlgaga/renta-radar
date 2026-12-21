"""SQLite ledger: exact amounts (TEXT decimals), provenance, chunks, telemetry.

Schema evolves through ordered, forward-only migrations tracked in `schema_migrations`.
Upgrades never drop data. Add a new migration by appending to MIGRATIONS (never edit old ones).
"""
from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from src.adapters.base import CasillaRecord

# --- migrations -----------------------------------------------------------------------------
_V1 = """
CREATE TABLE filings (
    id INTEGER PRIMARY KEY,
    tax_year INTEGER NOT NULL,
    filing_type TEXT NOT NULL,
    filing_version INTEGER NOT NULL,
    source_file TEXT NOT NULL,
    source_sha256 TEXT NOT NULL UNIQUE,
    adapter TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    UNIQUE (tax_year, filing_version)
);
CREATE TABLE casilla_values (
    id INTEGER PRIMARY KEY,
    filing_id INTEGER NOT NULL REFERENCES filings(id) ON DELETE CASCADE,
    tax_year INTEGER NOT NULL,
    casilla TEXT NOT NULL,
    raw_label TEXT NOT NULL,
    value TEXT NOT NULL,
    page INTEGER NOT NULL,
    section TEXT,
    extraction_confidence REAL NOT NULL,
    UNIQUE (filing_id, casilla)
);
CREATE INDEX idx_values_year_casilla ON casilla_values (tax_year, casilla);
"""

_V2 = """
CREATE TABLE chunks (
    chunk_id TEXT PRIMARY KEY,
    filing_id INTEGER NOT NULL REFERENCES filings(id) ON DELETE CASCADE,
    tax_year INTEGER NOT NULL,
    source_file TEXT NOT NULL,
    page INTEGER NOT NULL,
    section TEXT,
    casillas TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    vector_indexed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_chunks_year ON chunks (tax_year);
"""

_V3 = """
CREATE TABLE run_telemetry (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    mode TEXT NOT NULL,
    model TEXT NOT NULL,
    latency_ms INTEGER NOT NULL,
    tool_calls INTEGER NOT NULL,
    status TEXT NOT NULL
);
"""

MIGRATIONS: list[tuple[int, str, str]] = [
    (1, "filings and casilla values with provenance", _V1),
    (2, "text chunks for lexical/hybrid retrieval", _V2),
    (3, "run telemetry", _V3),
]
LATEST_VERSION = MIGRATIONS[-1][0]


def schema_version(conn: sqlite3.Connection) -> int:
    has = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not has:
        return 0
    row = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
    return row[0] or 0


def migrate(conn: sqlite3.Connection, target: int | None = None) -> int:
    """Apply pending migrations in order, each in its own transaction. Returns current version."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, description TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    conn.commit()
    current = schema_version(conn)
    target = LATEST_VERSION if target is None else target
    for version, description, sql in MIGRATIONS:
        if version <= current or version > target:
            continue
        try:
            conn.executescript("BEGIN;" + sql)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?)",
                (version, description, _now()),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        current = version
    return current


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# --- data access ----------------------------------------------------------------------------
@dataclass(frozen=True)
class Fact:
    year: int
    casilla: str
    value: Decimal
    raw_label: str
    source_file: str
    page: int
    extraction_confidence: float
    filing_type: str
    filing_version: int
    section: str | None = None

    def citation(self) -> dict:
        return {
            "year": self.year,
            "source_file": self.source_file,
            "page": self.page,
            "casilla": self.casilla,
            "raw_label": self.raw_label,
            "extraction_confidence": self.extraction_confidence,
        }


@dataclass(frozen=True)
class ChunkRow:
    chunk_id: str
    filing_id: int
    tax_year: int
    source_file: str
    page: int
    section: str
    casillas: tuple[str, ...]
    text: str


class Ledger:
    def __init__(self, path: Path | str, migrate_on_open: bool = True):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        # FastMCP runs sync tools in worker threads; callers serialize access (see register_tools)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if migrate_on_open:
            migrate(self.conn)

    def close(self) -> None:
        self.conn.close()

    @property
    def version(self) -> int:
        return schema_version(self.conn)

    # filings -------------------------------------------------------------------------------
    def has_sha(self, sha: str) -> bool:
        return self.conn.execute("SELECT 1 FROM filings WHERE source_sha256=?", (sha,)).fetchone() is not None

    def rewrite_sections(self, fn: Callable[[str], str]) -> int:
        """Apply `fn` to stored section names. Changed chunks are queued for re-indexing."""
        changed = 0
        with self.conn:
            for table, extra in (("chunks", ", vector_indexed=0"), ("casilla_values", "")):
                rows = self.conn.execute(f"SELECT DISTINCT section FROM {table} WHERE section IS NOT NULL")
                for (old,) in rows.fetchall():
                    if (new := fn(old)) != old:
                        changed += self.conn.execute(
                            f"UPDATE {table} SET section=?{extra} WHERE section=?", (new, old)
                        ).rowcount
        return changed

    def relabel(self, sha: str, records: Iterable[CasillaRecord], placeholder: str) -> int:
        """Give names to stored boxes that only have `placeholder`. Values are never changed: a row is
        touched only when box, value and page all match the fresh parse."""
        with self.conn:
            cur = self.conn.executemany(
                "UPDATE casilla_values SET raw_label=? WHERE casilla=? AND value=? AND page=? AND raw_label=?"
                " AND filing_id=(SELECT id FROM filings WHERE source_sha256=?)",
                [(r.raw_label, r.casilla, str(r.value), r.page, placeholder, sha)
                 for r in records if r.raw_label != placeholder],
            )
        return cur.rowcount

    def add_filing(
        self,
        *,
        tax_year: int,
        filing_type: str,
        source_file: str,
        sha256: str,
        adapter: str,
        records: Iterable[CasillaRecord],
        chunks: Iterable[ChunkRow],
    ) -> int:
        """Insert filing + values + chunks atomically. A later filing for the same year gets a
        higher filing_version and supersedes earlier ones in queries (earlier rows are kept)."""
        with self.conn:
            ver = (
                self.conn.execute(
                    "SELECT COALESCE(MAX(filing_version), 0) FROM filings WHERE tax_year=?",
                    (tax_year,),
                ).fetchone()[0]
                + 1
            )
            cur = self.conn.execute(
                "INSERT INTO filings (tax_year, filing_type, filing_version, source_file,"
                " source_sha256, adapter, ingested_at) VALUES (?,?,?,?,?,?,?)",
                (tax_year, filing_type, ver, source_file, sha256, adapter, _now()),
            )
            fid = int(cur.lastrowid or 0)
            self.conn.executemany(
                "INSERT INTO casilla_values (filing_id, tax_year, casilla, raw_label, value, page,"
                " section, extraction_confidence) VALUES (?,?,?,?,?,?,?,?)",
                [
                    (fid, tax_year, r.casilla, r.raw_label, str(r.value), r.page, r.section,
                     r.extraction_confidence)
                    for r in records
                ],
            )
            self.conn.executemany(
                "INSERT OR REPLACE INTO chunks (chunk_id, filing_id, tax_year, source_file, page,"
                " section, casillas, text) VALUES (?,?,?,?,?,?,?,?)",
                [
                    (c.chunk_id, fid, c.tax_year, c.source_file, c.page, c.section,
                     "|" + "|".join(c.casillas) + "|" if c.casillas else "", c.text)
                    for c in chunks
                ],
            )
        return fid

    def years(self) -> list[int]:
        return [r[0] for r in self.conn.execute("SELECT DISTINCT tax_year FROM filings ORDER BY 1")]

    def _latest_filing(self, year: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM filings WHERE tax_year=? ORDER BY filing_version DESC LIMIT 1", (year,)
        ).fetchone()

    def _fact(self, f: sqlite3.Row, r: sqlite3.Row) -> Fact:
        return Fact(
            year=f["tax_year"], casilla=r["casilla"], value=Decimal(r["value"]),
            raw_label=r["raw_label"], source_file=f["source_file"], page=r["page"],
            extraction_confidence=r["extraction_confidence"], filing_type=f["filing_type"],
            filing_version=f["filing_version"], section=r["section"],
        )

    def get_fact(self, year: int, casilla: str) -> Fact | None:
        f = self._latest_filing(year)
        if f is None:
            return None
        r = self.conn.execute(
            "SELECT * FROM casilla_values WHERE filing_id=? AND casilla=?", (f["id"], casilla)
        ).fetchone()
        return self._fact(f, r) if r else None

    def facts_for_year(self, year: int) -> dict[str, Fact]:
        f = self._latest_filing(year)
        if f is None:
            return {}
        rows = self.conn.execute("SELECT * FROM casilla_values WHERE filing_id=?", (f["id"],))
        return {r["casilla"]: self._fact(f, r) for r in rows}

    # chunks --------------------------------------------------------------------------------
    def chunks(
        self,
        *,
        year: int | None = None,
        year_min: int | None = None,
        year_max: int | None = None,
        section: str | None = None,
        casilla: str | None = None,
    ) -> list[ChunkRow]:
        """Chunks of the latest filing of each year, optionally filtered."""
        q = (
            "SELECT c.* FROM chunks c JOIN filings f ON f.id=c.filing_id WHERE f.filing_version="
            "(SELECT MAX(filing_version) FROM filings WHERE tax_year=f.tax_year)"
        )
        args: list = []
        for cond, val in (
            ("c.tax_year = ?", year), ("c.tax_year >= ?", year_min), ("c.tax_year <= ?", year_max),
            ("c.section = ?", section),
        ):
            if val is not None:
                q += f" AND {cond}"
                args.append(val)
        if casilla:
            q += " AND c.casillas LIKE ?"
            args.append(f"%|{casilla}|%")
        q += " ORDER BY c.tax_year, c.page, c.chunk_id"
        return [
            ChunkRow(r["chunk_id"], r["filing_id"], r["tax_year"], r["source_file"], r["page"],
                     r["section"] or "", tuple(x for x in r["casillas"].split("|") if x), r["text"])
            for r in self.conn.execute(q, args)
        ]

    def unindexed_chunks(self) -> list[ChunkRow]:
        rows = self.conn.execute("SELECT chunk_id FROM chunks WHERE vector_indexed=0").fetchall()
        ids = {r[0] for r in rows}
        return [c for c in self.chunks() if c.chunk_id in ids]

    def mark_indexed(self, chunk_ids: Iterable[str]) -> None:
        with self.conn:
            self.conn.executemany(
                "UPDATE chunks SET vector_indexed=1 WHERE chunk_id=?", [(c,) for c in chunk_ids]
            )

    # telemetry -----------------------------------------------------------------------------
    def log_run(self, mode: str, model: str, latency_ms: int, tool_calls: int, status: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO run_telemetry (ts, mode, model, latency_ms, tool_calls, status)"
                " VALUES (?,?,?,?,?,?)",
                (_now(), mode, model, latency_ms, tool_calls, status),
            )

    def telemetry(self, limit: int = 20) -> list[sqlite3.Row]:
        return list(
            self.conn.execute("SELECT * FROM run_telemetry ORDER BY id DESC LIMIT ?", (limit,))
        )


