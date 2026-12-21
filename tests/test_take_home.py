"""Money kept: what each source leaves after social security and tax. Calculated, never a box."""
import sqlite3
from dataclasses import replace
from decimal import Decimal

import pytest

from src.viz.catalogue import load_charts
from src.viz.dashboards import build_dashboards
from src.viz.export import export_metrics
from tests.test_charts_dashboards import panels

CHARTS = load_charts()


def D(tools, year, alias):
    return Decimal(tools.get_casilla(year, alias)["value"])


def test_each_source_keeps_its_income_less_what_was_withheld(tools):
    year = next(y for y in tools.take_home([2023])["years"])
    parts = {p["query"]: p for p in year["parts"]}
    work = parts["net_work"]
    assert Decimal(work["net"]) == (D(tools, 2023, "work_income_gross") - D(tools, 2023, "social_security")
                                    - D(tools, 2023, "salary_withholding"))
    assert Decimal(parts["net_capital"]["net"]) == (D(tools, 2023, "capital_income_savings_net")
                                                    - D(tools, 2023, "capital_withholding"))
    assert Decimal(parts["net_gains"]["net"]) == (D(tools, 2023, "capital_gains_savings")
                                                  - D(tools, 2023, "capital_gains_withholding"))
    total = parts["net_total"]  # after the year's actual tax, not the withholding
    gross = sum(D(tools, 2023, a) for a in ("work_income_gross", "capital_income_savings_net", "capital_gains_savings"))
    assert Decimal(total["net"]) == gross - D(tools, 2023, "social_security") - D(tools, 2023, "cuota_liquida")
    assert Decimal(total["kept_pct"]) == (Decimal(total["net"]) / gross * 100).quantize(Decimal("0.01"))
    assert work["casillas"] and year["year"] == 2023


def test_a_capital_loss_lowers_the_total_and_has_no_kept_percentage(tools):
    parts = {p["query"]: p for p in tools.take_home([2019])["years"][0]["parts"]}
    assert Decimal(parts["net_gains"]["net"]) < 0 and parts["net_gains"]["kept_pct"] is None


def test_a_missing_box_leaves_a_gap_not_a_zero(tools, monkeypatch):
    real = tools._lookup
    monkeypatch.setattr(tools, "_lookup", lambda y, q: real(y, "no_such_figure" if q == "social_security" else q))
    parts = {p["query"]: p for p in tools.take_home([2023])["years"][0]["parts"]}
    assert parts["net_work"]["net"] is None and parts["net_total"]["net"] is None
    assert parts["net_work"]["missing"] == ["social_security"] and parts["net_capital"]["net"] is not None


def test_export_and_page_show_net_income_by_year_and_between_two_years(tools, tmp_path):
    out = tmp_path / "m.db"
    export_metrics(tools, CHARTS, out, runs=[], dataset="synthetic")
    db = sqlite3.connect(out)
    for metric in ("net_work", "net_capital", "net_gains", "net_total", "kept_total"):
        assert db.execute("SELECT COUNT(value) FROM takehome WHERE metric=?", (metric,)).fetchone()[0] >= 5, metric
    assert db.execute("SELECT pct FROM versus WHERE metric='net_total' AND year=2023 AND base=2022").fetchone()[0]
    d = build_dashboards(CHARTS)["at-a-glance"]
    titles = [p["title"] for p in panels(d)]
    assert {"Money kept over the years", "Money kept, year by year", "Share of income kept (%)"} <= set(titles)
    assert sum(t.startswith("Kept") and "$year" in t for t in titles) == 4


@pytest.mark.parametrize("extra,expected", [("0", "0"), ("10.00", None)])
def test_no_gains_withholding_is_zero_only_if_the_total_allows_it(tools, monkeypatch, extra, expected):
    real = tools._lookup
    salary, capital = (real(2023, a).fact.value for a in ("salary_withholding", "capital_withholding"))

    def lookup(year, query):
        if query == "capital_gains_withholding":
            return real(year, "no_such_figure")
        found = real(year, query)
        if query == "withholdings_total":
            found = replace(found, fact=replace(found.fact, value=salary + capital + Decimal(extra)))
        return found

    monkeypatch.setattr(tools, "_lookup", lookup)
    part = next(p for p in tools.take_home([2023])["years"][0]["parts"] if p["query"] == "net_gains")
    if expected is None:
        assert part["net"] is None and part["missing"] == ["capital_gains_withholding"]
    else:
        assert Decimal(part["deducted"]) == 0 and Decimal(part["net"]) == real(2023, "capital_gains_savings").fact.value
        assert real(2023, "withholdings_total").casilla in part["casillas"]
