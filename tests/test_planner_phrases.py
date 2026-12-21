"""Phrasings that used to be answered confidently with the wrong thing."""
import pytest

from src.client.planner import overall_status, plan, run_plan

YEARS = [2018, 2019, 2020, 2021, 2022, 2023]


@pytest.mark.parametrize("question", [
    "salary since 2020", "salario desde 2020", "salary from 2020 onwards",
])
def test_since_a_year_means_that_year_to_the_latest(adapter, question):
    assert plan(question, adapter, YEARS).years == [2020, 2021, 2022, 2023]


@pytest.mark.parametrize("question", [
    "salary for the last 3 years", "salary over the past three years", "salario de los últimos 3 años",
])
def test_last_n_years_means_the_latest_n_filings(adapter, question):
    assert plan(question, adapter, YEARS).years == [2021, 2022, 2023]


def test_since_does_not_override_an_explicit_range(adapter):
    assert plan("salary since 2019 to 2020", adapter, YEARS).years == [2019, 2020]


@pytest.mark.parametrize("question", ["intereses de demora 2023", "late payment interest in 2023"])
def test_late_payment_interest_is_not_deposit_interest(adapter, tools, question):
    calls = run_plan(plan(question, adapter, tools.ledger.years()), tools)
    assert overall_status(calls) == "not_found" and calls[0].result["citations"] == []


@pytest.mark.parametrize("question", ["marginal tax rate 2023", "tipo marginal 2023"])
def test_marginal_rate_is_not_answered_with_effective_rate(adapter, tools, question):
    calls = run_plan(plan(question, adapter, tools.ledger.years()), tools)
    assert overall_status(calls) == "not_found" and calls[0].name == "none"
    assert "marginal" in calls[0].result["notes"][0]
