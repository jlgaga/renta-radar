"""Every alias has exactly one place on the dashboards."""
import pytest
import yaml

from src.config import ROOT
from src.viz.catalogue import load_charts


def _aliases(name: str) -> set[str]:
    return set(yaml.safe_load((ROOT / "config" / name).read_text(encoding="utf-8"))["aliases"])


@pytest.mark.parametrize("name", ["casilla_aliases.yaml", "casilla_aliases.demo.yaml"])
def test_every_alias_is_in_exactly_one_topic(name):
    listed = [m for t in load_charts().topics for m in t.metrics]
    assert len(listed) == len(set(listed))
    assert _aliases(name) - set(listed) == set()


def test_overview_figures_and_colours():
    charts = load_charts()
    assert [t.key for t in charts.topics] == [
        "work", "capital_income", "capital_gains", "pensions", "bases", "tax"]
    members = {m for t in charts.topics for m in t.metrics}
    assert list(charts.income_mix) == [
        "work_income_gross", "cd_interest", "capital_gains_savings", "dividend_income"]
    assert set(charts.income_mix) <= members and set(charts.result) <= members
    assert len(set(charts.income_mix.values())) == 4
    assert charts.refund_colour != charts.due_colour
