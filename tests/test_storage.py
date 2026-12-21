import sqlite3

from src.ingestion.indexer import ingest_paths
from src.storage.sqlite_db import LATEST_VERSION, MIGRATIONS, Ledger, migrate, schema_version


def test_fresh_db_reaches_latest_and_records_each_migration():
    led = Ledger(":memory:")
    rows = led.conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
    assert [r[0] for r in rows] == [m[0] for m in MIGRATIONS]
    assert led.version == LATEST_VERSION == 3


def test_upgrade_from_v1_is_non_destructive(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    assert migrate(conn, target=1) == 1
    conn.execute("INSERT INTO filings (tax_year, filing_type, filing_version, source_file,"
                 " source_sha256, adapter, ingested_at) VALUES (2020,'original',1,'a.txt','x','m','t')")
    conn.execute("INSERT INTO casilla_values (filing_id, tax_year, casilla, raw_label, value, page,"
                 " extraction_confidence) VALUES (1,2020,'0003','l','10.00',1,1.0)")
    conn.commit()
    conn.close()
    led = Ledger(path)  # opening applies v2, v3
    assert led.version == LATEST_VERSION
    fact = led.get_fact(2020, "0003")
    assert fact is not None and str(fact.value) == "10.00"
    led.conn.execute("SELECT * FROM chunks").fetchall()
    led.conn.execute("SELECT * FROM run_telemetry").fetchall()


def test_migrate_is_idempotent():
    led = Ledger(":memory:")
    assert migrate(led.conn) == LATEST_VERSION
    assert schema_version(led.conn) == LATEST_VERSION
    assert led.conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == len(MIGRATIONS)


def test_incremental_skip_and_dry_run(adapter, tmp_path):
    from tests.conftest import SAMPLES

    led = Ledger(":memory:")
    dry = ingest_paths([SAMPLES], led, adapter, dry_run=True)
    assert len(dry.would_ingest) == 6 and led.years() == []
    first = ingest_paths([SAMPLES], led, adapter)
    assert len(first.ingested) == 6 and led.years() == list(range(2018, 2024))
    second = ingest_paths([SAMPLES], led, adapter)
    assert second.ingested == [] and len(second.skipped_unchanged) == 6


def test_complementaria_supersedes_but_keeps_history(adapter, write_filing):
    led = Ledger(":memory:")
    a = write_filing("a.txt", 2022, {"0003": "1.000,00"})
    b = write_filing("b.txt", 2022, {"0003": "1.500,00"}, ftype="COMPLEMENTARIA")
    ingest_paths([a], led, adapter)
    ingest_paths([b], led, adapter)
    fact = led.get_fact(2022, "0003")
    assert str(fact.value) == "1500.00" and fact.filing_version == 2
    assert fact.filing_type == "complementaria"
    assert led.conn.execute("SELECT COUNT(*) FROM filings").fetchone()[0] == 2


def test_unrecognised_and_unreadable_files_are_reported(adapter, tmp_path):
    (tmp_path / "notes.txt").write_text("just some text", encoding="utf-8")
    (tmp_path / "bad.pdf").write_bytes(b"not a pdf")
    rep = ingest_paths([tmp_path], Ledger(":memory:"), adapter)
    assert rep.ingested == [] and len(rep.skipped_unrecognized) == 2 and rep.warnings


def test_telemetry_logging():
    led = Ledger(":memory:")
    led.log_run("local", "none", 12, 2, "ok")
    (row,) = led.telemetry()
    assert (row["mode"], row["latency_ms"], row["tool_calls"]) == ("local", 12, 2)
