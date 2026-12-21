# src/storage

* `sqlite_db.py` — the ledger. Amounts are stored as TEXT decimals (exact). Tables: `filings`,
  `casilla_values` (provenance: year, file, page, raw label, confidence), `chunks`, `run_telemetry`,
  `schema_migrations`.
* **Migrations:** append `(version, description, sql)` to `MIGRATIONS`; never edit old entries.
  Each runs in a transaction and upgrades are non-destructive. `make doctor` and
  `tests/test_storage.py` verify the version (currently 3).
* `qdrant_store.py` — dense vectors + payload filters (year, year range, section, casilla). The
  collection name includes the embedder id so different embedders never mix.
* `retrieval.py` — hybrid search: Qdrant dense + SQLite BM25, fused with RRF; lexical-only (with a
  note) when Qdrant is unavailable.
