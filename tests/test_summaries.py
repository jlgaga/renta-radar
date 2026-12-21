"""Averages, highest, lowest and totals are computed in Python, never by the model."""
import pytest

from src.client.planner import all_citations, collect_values, plan, run_plan
from src.client.render import render_calls

YEARS = [2021, 2022, 2023]


def _run(question, tools):
    calls = run_plan(plan(question, tools.adapter, tools.ledger.years()), tools)
    return calls, calls[0].result


def test_summary_statistics_are_exact_and_cited(tools):
    calls, res = _run("average salary 2021 to 2023", tools)
    s = res["series"][0]
    assert calls[0].name == "summarize_casillas" and res["status"] == "ok"
    assert (s["total"], s["average"], s["years_used"], s["missing_years"]) == ("155040.00", "51680.00", YEARS, [])
    assert s["highest"] == {"value": "55900.00", "years": [2023]}
    assert s["lowest"] == {"value": "46800.00", "years": [2021]}
    assert len(all_citations(calls)) == 3
    assert "51680.00" in render_calls(calls) and collect_values(calls)["average:work_income_gross"] == "51680.00"


def test_missing_years_are_named_and_never_filled_in(tools):
    _, res = _run("total salary 2022 to 2024", tools)
    s = res["series"][0]
    assert (s["years_used"], s["missing_years"], s["total"]) == ([2022, 2023], [2024], "108240.00")
    assert any("2024" in n for n in res["notes"])


def test_no_values_means_no_statistics(tools):
    _, res = _run("highest salary 2010 to 2011", tools)
    s = res["series"][0]
    assert res["status"] == "not_found" and s["total"] is None and s["highest"] is None


def test_ambiguous_term_gets_no_statistics(tools):
    _, res = _run("average cuota 2021 to 2023", tools)
    assert res["status"] == "ambiguous" and res["series"][0]["average"] is None


@pytest.mark.parametrize("question", [
    "which year had the highest salary", "salario medio 2021 a 2023", "promedio de salario 2021-2023",
    "sueldo máximo 2021 a 2023", "salary in total since 2021", "lowest salary 2021-2023",
])
def test_aggregate_words_ask_for_a_summary(tools, question):
    assert plan(question, tools.adapter, YEARS).intent == "summary"


@pytest.mark.parametrize("question", ["total salary 2023", "salary 2021 to 2023", "net tax total 2022"])
def test_one_year_or_no_aggregate_word_is_not_a_summary(tools, question):
    assert plan(question, tools.adapter, YEARS).intent != "summary"
