"""Synthetic data for the dashboards, and the export Grafana reads."""

import sqlite3
from dataclasses import replace
from decimal import Decimal

import pytest
import yaml

from src.config import ROOT
from src.storage.sqlite_db import Ledger
from src.viz.catalogue import load_charts
from src.viz.export import export_metrics


def test_samples_cover_2018_to_2023_and_reconcile(tools):
    assert tools.ledger.years() == [2018, 2019, 2020, 2021, 2022, 2023]
    for year in tools.ledger.years():
        assert tools.reconcile_filing(year)["all_passed"], year


def test_samples_show_a_gap_a_loss_and_a_refund(tools):
    assert tools.get_casilla(2020, "dividend_income")["status"] == "not_found"
    assert tools.get_casilla(2019, "capital_gains_savings")["value"] == "-200.00"
    assert tools.get_casilla(2020, "cuota_diferencial")["value"] == "-680.00"


# --- export ---------------------------------------------------------------------------------
RUNS = [{"ts": "2026-01-02T03:04:05+00:00", "mode": "local", "model": "none", "latency_ms": 7,
         "tool_calls": 1, "status": "ok"}]


@pytest.fixture
def db(tools, tmp_path):
    out = tmp_path / "metrics.db"
    export_metrics(tools, load_charts(), out, runs=RUNS, dataset="synthetic")
    conn = sqlite3.connect(out)
    yield conn
    conn.close()


def _point(db, metric, year):
    return db.execute("SELECT value_text, value, status, note FROM tax_points WHERE metric=? AND year=?",
                      (metric, year)).fetchone()


def _sources(db, metric, year):
    return [r[0] for r in db.execute("SELECT casilla FROM tax_sources WHERE metric=? AND year=? ORDER BY casilla",
                                     (metric, year))]


def test_points_equal_tool_results(db, tools):
    rows = db.execute("SELECT metric, year, value_text FROM tax_points "
                      "WHERE status='ok' AND topic NOT IN ('rates','overview')").fetchall()
    assert len(rows) > 100
    for metric, year, text in rows:
        assert Decimal(text) == Decimal(tools.get_casilla(year, metric)["value"]), (metric, year)


def test_every_figure_has_a_row_for_every_year(db):
    counts = db.execute("SELECT metric, COUNT(*) FROM tax_points GROUP BY metric").fetchall()
    assert counts and {n for _, n in counts} == {6}


def test_missing_is_null_with_status(db):
    assert _point(db, "dividend_income", 2020)[:3] == (None, None, "not_found")


def test_net_loss_is_calculated(db):
    text, value, status, note = _point(db, "capital_gains_savings", 2019)
    assert (text, value, status) == ("-200.00", -200.0, "ok") and "calculated" in note
    assert _sources(db, "capital_gains_savings", 2019) == ["0422", "0423"]


def test_net_box_wins(db):
    assert _point(db, "capital_gains_savings", 2023)[0] == "950.00"
    assert _sources(db, "capital_gains_savings", 2023) == ["0424"]


def test_ambiguous_has_no_value(db):
    assert _point(db, "cuota", 2023)[:3] == (None, None, "ambiguous")
    assert db.execute("SELECT has_data, coverage FROM figures WHERE metric='cuota'").fetchone() == (0, "ambiguous")


def test_rates_and_result(db):
    assert _point(db, "effective_rate_on_taxable_base", 2023)[0] == "22.75"
    assert _point(db, "result", 2020)[0] == "-680.00"  # demo catalogue: cuota_diferencial


def test_other_tables(db):
    assert db.execute("SELECT dataset, schema_version FROM meta").fetchone() == ("synthetic", 3)
    assert db.execute("SELECT mode, latency_ms, time FROM runs").fetchone() == ("local", 7, 1767323045)
    assert db.execute("SELECT COUNT(*) FROM checks WHERE result != 'pass'").fetchone() == (0,)
    assert db.execute("SELECT value_text FROM boxes WHERE year=2023 AND casilla='0003'").fetchone() == ("55900.00",)
    assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)


def test_no_filing_text_or_file_names(db):
    dump = "\n".join(db.iterdump())
    for secret in ("synthetic.txt", "PEREZ", "00000000T", "Ficticia", "Cupones de bonos corporativos y soberanos ."):
        assert secret not in dump


def test_empty_ledger_keeps_previous_file(adapter, tmp_path):
    from src.mcp_servers.tax_rag_server import TaxTools

    out = tmp_path / "metrics.db"
    out.write_bytes(b"previous")
    with pytest.raises(ValueError, match="make ingest"):
        export_metrics(TaxTools(Ledger(":memory:"), adapter), load_charts(), out, runs=[], dataset="real")
    assert out.read_bytes() == b"previous" and list(tmp_path.iterdir()) == [out]


def test_exports_with_the_real_catalogue(write_filing, tmp_path):
    from src.adapters import get_adapter
    from src.ingestion.indexer import ingest_paths
    from src.mcp_servers.tax_rag_server import TaxTools

    adapter = get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")
    ledger = Ledger(":memory:")
    ingest_paths([write_filing("r.txt", 2023, {"0012": "100,00", "0670": "-5,00", "0422": "1,00", "0423": "3,00"})],
                 ledger, adapter)
    out = tmp_path / "m.db"
    export_metrics(TaxTools(ledger, adapter), load_charts(), out, runs=[], dataset="real")
    conn = sqlite3.connect(out)
    assert _point(conn, "result", 2023)[0] == "-5.00"  # tax_result wins over cuota_diferencial
    assert _point(conn, "capital_gains_savings", 2023)[0] == "-2.00"
    assert conn.execute("SELECT has_data FROM figures WHERE metric='work_income_gross'").fetchone() == (1,)
    conn.close()


def test_result_strip_labels_the_sign(db):
    rows = dict(db.execute("SELECT year, outcome FROM results").fetchall())
    assert len(rows) == 6 and rows[2020] == "Refunded" and rows[2023] == "To pay"
    assert db.execute("SELECT label, value_text FROM results WHERE year=2020").fetchone() == (
        "2020 · Refunded", "-680.00")


@pytest.mark.parametrize(("value", "outcome"), [("5.00", "To pay"), ("-5.00", "Refunded"), ("0.00", "Nothing due"),
                                                (None, "No value")])
def test_outcome_words(value, outcome):
    from src.viz.export import outcome_of

    assert outcome_of(value) == outcome


def test_every_figure_has_a_plain_title(db):
    charts = load_charts()
    for name in ("casilla_aliases.yaml", "casilla_aliases.demo.yaml"):
        aliases = yaml.safe_load((ROOT / "config" / name).read_text(encoding="utf-8"))["aliases"]
        assert set(aliases) - set(charts.titles) == set(), name
    assert db.execute("SELECT title FROM figures WHERE metric='cd_interest'").fetchone() == ("Deposit interest",)
    assert db.execute("SELECT title FROM tax_points WHERE metric='work_income_gross' LIMIT 1").fetchone() == (
        "Gross salary",)


def test_group_aliases_are_not_reported_as_missing(write_filing, tmp_path):
    from src.adapters import get_adapter
    from src.ingestion.indexer import ingest_paths
    from src.mcp_servers.tax_rag_server import TaxTools

    adapter = get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")
    ledger = Ledger(":memory:")
    ingest_paths([write_filing("r.txt", 2023, {"0012": "100,00"})], ledger, adapter)
    out = tmp_path / "m.db"
    export_metrics(TaxTools(ledger, adapter), load_charts(), out, runs=[], dataset="real")
    conn = sqlite3.connect(out)
    assert conn.execute("SELECT COUNT(*) FROM figures WHERE metric='capital_gains'").fetchone() == (0,)
    conn.close()


def test_grid_has_one_column_per_year_and_says_what_is_in_each(db):
    cursor = db.execute("SELECT * FROM grid")
    columns = [c[0] for c in cursor.description]
    assert columns[:1] == ["Figure"] and columns[1:] == [str(y) for y in range(2018, 2024)]
    rows = {r[0]: dict(zip(columns[1:], r[1:], strict=True)) for r in cursor.fetchall()}
    assert rows["Dividends"]["2020"] == "gap" and rows["Dividends"]["2023"] == "value"
    assert rows["Net capital gains (savings)"]["2019"] == "below zero"


def test_hidden_figures_are_left_off_the_dashboards(tools, tmp_path):
    charts = load_charts()
    assert charts.hidden == ("personal_minimum",)  # state and regional are charted instead
    out = tmp_path / "hidden.db"
    export_metrics(tools, replace(charts, hidden=("dividend_income",)), out, runs=[], dataset="synthetic")
    conn = sqlite3.connect(out)
    for table in ("figures", "tax_points"):
        assert not conn.execute(f"SELECT 1 FROM {table} WHERE metric = 'dividend_income'").fetchone(), table
    conn.close()
