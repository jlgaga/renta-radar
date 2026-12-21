"""The one-page view: shares and changes computed in Python, drawn many ways."""
import sqlite3
from decimal import Decimal

import pytest

from src.viz.catalogue import load_charts
from src.viz.dashboards import build_dashboards
from src.viz.export import export_metrics
from tests.test_charts_dashboards import panels, queries, substitute

CHARTS = load_charts()
YEARS = [2018, 2019, 2020, 2021, 2022, 2023]


@pytest.fixture
def db(tools, tmp_path):
    out = tmp_path / "metrics.db"
    export_metrics(tools, CHARTS, out, runs=[], dataset="synthetic")
    conn = sqlite3.connect(out)
    yield conn
    conn.close()


def test_composition_is_each_source_over_the_declared_positive_amounts(tools):
    out = tools.composition(["work_income_gross", "capital_gains_savings", "dividend_income"], [2019, 2020])
    y2019, y2020 = out["years"]
    # 2019 has a capital loss: it is left out and named, never netted against the rest
    assert y2019["left_out"] == ["capital_gains_savings"]
    assert sum(Decimal(p["share_pct"]) for p in y2019["parts"]) == Decimal("100.00")
    assert y2020["left_out"] == ["dividend_income"]  # no value that year
    salary = y2019["parts"][0]
    assert salary["query"] == "work_income_gross" and Decimal("99") < Decimal(salary["share_pct"]) < 100
    total = {p["query"]: p for p in out["total"]}
    assert Decimal(total["work_income_gross"]["value"]) == sum(
        Decimal(y["parts"][0]["value"]) for y in out["years"])
    assert out["citations"]


def test_export_holds_shares_and_yearly_changes(db):
    shares = db.execute("SELECT share FROM shares WHERE year = 2023").fetchall()
    assert len(shares) == 4 and abs(sum(s for (s,) in shares) - 100) < 0.05
    assert db.execute("SELECT value FROM yoy WHERE metric='work_income_gross' AND year=2023").fetchone() == (6.8,)
    assert db.execute("SELECT value FROM yoy WHERE metric='work_income_gross' AND year=2018").fetchone() == (None,)
    for table in ("heat_change", "heat_share"):
        columns = [r[1] for r in db.execute(f"PRAGMA table_info({table})")]
        assert columns == ["Figure", *map(str, YEARS)] and db.execute(f"SELECT * FROM {table}").fetchall(), table


@pytest.mark.parametrize("lang", ["en", "es"])
def test_glance_has_many_chart_types_and_no_overlap(lang):
    d = build_dashboards(CHARTS, lang)["at-a-glance"]
    kinds = [p["type"] for p in panels(d)]
    assert {"stat", "trend", "piechart", "table", "barchart", "bargauge"} <= set(kinds)
    assert kinds.count("piechart") >= 3 and kinds.count("trend") >= 4
    cells = set()
    for p in d["panels"]:
        g = p["gridPos"]
        own = {(x, y) for x in range(g["x"], g["x"] + g["w"]) for y in range(g["y"], g["y"] + g["h"])}
        assert not own & cells and g["x"] + g["w"] <= 24, p["title"]
        cells |= own
    assert all(p.get("description") for p in panels(d) if p["title"] and p["type"] != "row")


def test_glance_queries_run(db):
    for title, sql in queries(build_dashboards(CHARTS)["at-a-glance"]):
        assert db.execute(substitute(sql)).fetchall(), title


def test_every_pie_has_slices_and_the_same_colour_per_source(db):
    pies = [p for p in panels(build_dashboards(CHARTS)["at-a-glance"]) if p["type"] == "piechart"]
    for p in pies:
        rows = db.execute(substitute(p["targets"][0]["queryText"])).fetchall()
        assert any(v is not None for r in rows for v in r), p["title"]
    latest, every = pies[0], pies[1]
    assert latest["fieldConfig"]["overrides"] == every["fieldConfig"]["overrides"] != []


def test_heatmaps_show_every_row(db):
    for p in panels(build_dashboards(CHARTS)["at-a-glance"]):
        if p["title"].startswith("Heatmap"):
            table = p["targets"][0]["queryText"].split()[-1]
            rows = db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            assert p["gridPos"]["h"] >= rows + 2 and p["gridPos"]["w"] == 24, p["title"]


def test_versus_measures_the_chosen_year_against_any_other(tools):
    later = tools.versus(["work_income_gross"], 2023, 2021)["series"][0]
    earlier = tools.versus(["work_income_gross"], 2021, 2023)["series"][0]
    assert Decimal(later["delta"]) == -Decimal(earlier["delta"]) > 0
    assert Decimal(later["pct"]) > 0 > Decimal(earlier["pct"])
    assert tools.versus(["dividend_income"], 2021, 2020)["series"][0]["pct"] is None  # 2020 has none
    rate = next(s for s in tools.versus([], 2019, 2018)["rates"]
                if s["query"] == "effective_rate_on_taxable_base")
    assert Decimal(rate["delta"]) == Decimal(rate["value"]) - Decimal(rate["base_value"])


def test_export_holds_every_ordered_pair_of_years(db):
    pairs = db.execute("SELECT COUNT(*) FROM (SELECT DISTINCT year, base FROM versus)").fetchone()[0]
    assert pairs == len(YEARS) * (len(YEARS) - 1)
    value, pct = db.execute("SELECT value, pct FROM versus WHERE metric='work_income_gross' "
                            "AND year=2023 AND base=2022").fetchone()
    assert (value, pct) == (55900.0, 6.8)


def test_glance_follows_the_two_chosen_years():
    d = build_dashboards(CHARTS)["at-a-glance"]
    assert [v["name"] for v in d["templating"]["list"]] == ["year", "base"]
    tiles = [p for p in panels(d) if p["type"] == "stat" and "$" in p["title"]]
    assert len(tiles) == 18  # nine figures, each with its difference
    assert all("$year" in p["targets"][0]["queryText"] for p in tiles)
    donuts = [p["title"] for p in panels(d) if p["type"] == "piechart"]
    assert [t for t in donuts if t.endswith("where the income came from")] == ["$year: where the income came from"]


def test_comparison_table_shows_every_row_and_colours_falls_as_falls(db):
    table = next(p for p in panels(build_dashboards(CHARTS)["at-a-glance"]) if p["title"] == "$year against $base")
    sql = substitute(table["targets"][0]["queryText"])
    rows = db.execute(sql).fetchall()
    assert table["gridPos"]["h"] >= len(rows) + 3
    columns = [c[0] for c in db.execute(sql).description]
    assert all(isinstance(r[columns.index("Change %")], str) for r in rows if r[columns.index("Change %")] is not None)


def test_the_page_is_two_blocks_the_chosen_years_then_all_years():
    d = build_dashboards(CHARTS)["at-a-glance"]
    ordered = sorted(d["panels"], key=lambda p: (p["gridPos"]["y"], p["gridPos"]["x"]))
    rows = [p for p in ordered if p["type"] == "row"]
    assert [(r["title"], r["collapsed"]) for r in rows] == [("$year compared with $base", False),
                                                            ("Over the years", False)]
    split = rows[1]["gridPos"]["y"]
    for p in ordered:
        if p["type"] == "row" or p["gridPos"]["y"] == 0:  # the heading and the data marker
            continue
        chosen = "$year" in p["targets"][0]["queryText"]
        assert chosen == (p["gridPos"]["y"] < split), p["title"]
