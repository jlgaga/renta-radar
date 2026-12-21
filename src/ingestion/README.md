# src/ingestion

File → text → casillas + scrubbed chunks.

* `pdf_extractor.py` — per-page text (`.pdf` via pypdf, `.txt` with `\f` page breaks), file SHA-256.
* `casilla_parser.py` — `[0003] Label ..... 52.340,00` → exact `Decimal` + page/section/confidence
  (1.0 strict bracketed line, 0.7 loose line). Handles `-x`, `(x)`, `x-`, Spanish thousands.
* `pii_scrubber.py` — masks NIF/NIE, IBAN, accounts, email, phone, addresses, names → `[NIF_1]`.
  Also builds the **Redaction Receipt** used by public mode.
* `embedder.py` — `fastembed` (CPU ONNX, bounded batches) or `hash` (offline, deterministic).
* `verify.py` — `make verify-rebuild`: ingest again into a temporary ledger and compare.
* `indexer.py` — pipeline. Skips files whose SHA is already ingested; `--dry-run` writes nothing;
  PII is masked **before** chunk text is stored; vectors deferred (not lost) if Qdrant is down.

Re-ingesting a changed file for the same year creates a higher `filing_version`; queries use the latest.
