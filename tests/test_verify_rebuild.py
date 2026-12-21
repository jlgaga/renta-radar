"""Rebuilding from the source files must give the same ledger and the same chart data."""
from decimal import Decimal

from src.config import load_settings
from src.ingestion.indexer import ingest_paths
from src.ingestion.verify import verify_rebuild
from src.storage.sqlite_db import Ledger
from tests.conftest import SAMPLES


def settings_for(tmp_path, adapter):
    s = load_settings()
    s.db_path, s.raw_pdfs = tmp_path / "ledger.db", SAMPLES
    s.aliases_path = load_settings("demo").aliases_path
    ledger = Ledger(s.db_path)
    ingest_paths([SAMPLES], ledger, adapter)
    ledger.close()
    return s


def test_a_fresh_rebuild_matches_and_leaves_nothing_behind(tmp_path, adapter):
    s = settings_for(tmp_path, adapter)
    before = s.db_path.read_bytes()
    report = verify_rebuild(s)
    assert report.ok and report.boxes == report.rebuilt > 0 and report.filings == 6
    assert (report.only_current, report.only_rebuilt, report.differing, report.chart_tables) == ([], [], [], [])
    assert s.db_path.read_bytes() == before and [p.name for p in tmp_path.iterdir()] == ["ledger.db"]


def test_a_changed_figure_is_reported_by_year_and_box_without_its_value(tmp_path, adapter):
    s = settings_for(tmp_path, adapter)
    ledger = Ledger(s.db_path)
    with ledger.conn:
        ledger.conn.execute("UPDATE casilla_values SET value='98765.43' WHERE casilla='0003'")
    ledger.close()
    report = verify_rebuild(s)
    assert not report.ok and (2022, "0003") in report.differing and report.chart_tables
    text = report.text()
    assert "2022 0003" in text and "98765" not in text and str(Decimal("52340.00")) not in text


def test_no_ledger_or_no_files_is_not_a_pass(tmp_path):
    s = load_settings()
    s.db_path, s.raw_pdfs = tmp_path / "none.db", tmp_path / "empty"
    report = verify_rebuild(s)
    assert not report.ok and "nothing to compare" in report.text()
