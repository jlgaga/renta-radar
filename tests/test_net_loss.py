"""The net savings box is empty in a loss year: the figure is then gains total minus losses total."""
from decimal import Decimal

import pytest

from src.adapters import get_adapter
from src.adapters.base import CasillaRecord
from src.client.planner import collect_values, plan, run_plan
from src.config import ROOT
from src.ingestion.indexer import ingest_paths
from src.mcp_servers.tax_rag_server import TaxTools
from src.storage.sqlite_db import Ledger

NET, GAINS, LOSSES = "0424", "0422", "0423"


@pytest.fixture
def make_tools(write_filing):
    adapter = get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")

    def _make(*filings: tuple[int, dict]):
        ledger = Ledger(":memory:")
        ingest_paths([write_filing(f"f{y}.txt", y, v) for y, v in filings], ledger, adapter)
        return TaxTools(ledger, adapter)

    return _make


def _net(tools, query="capital_gains_savings", year=2023):
    return tools.get_casilla(year, query)


def test_net_loss_is_calculated_and_cites_both_totals(make_tools):
    r = _net(make_tools((2023, {GAINS: "100,00", LOSSES: "400,00"})))
    assert (r["status"], r["value"], r["casilla"]) == ("ok", "-300.00", "0422-0423")
    assert [c["casilla"] for c in r["citations"]] == [GAINS, LOSSES]
    assert any("calculated" in n for n in r["notes"])


def test_the_form_box_wins_when_present(make_tools):
    r = _net(make_tools((2023, {NET: "700,00", GAINS: "900,00", LOSSES: "200,00"})))
    assert (r["value"], r["casilla"]) == ("700.00", NET)


@pytest.mark.parametrize("values", [
    {LOSSES: "400,00"},                      # no gains total: never assumed zero
    {GAINS: "400,00"},                       # no losses total
    {GAINS: "400,00", LOSSES: "100,00"},     # not a loss, yet the box is empty: something is off
])
def test_abstains_unless_both_totals_show_a_loss(make_tools, values):
    assert _net(make_tools((2023, values)))["status"] == "not_found"


def test_asking_for_the_box_number_reads_the_box_only(make_tools):
    assert _net(make_tools((2023, {GAINS: "100,00", LOSSES: "400,00"})), NET)["status"] == "not_found"


def test_comparison_uses_the_calculated_loss(make_tools):
    tools = make_tools((2022, {NET: "500,00"}), (2023, {GAINS: "100,00", LOSSES: "400,00"}))
    r = tools.compare_casillas(["capital_gains_savings"], [2022, 2023])
    assert r["series"][0]["points"][1]["delta"] == "-800.00"
    assert {(c["year"], c["casilla"]) for c in r["citations"]} == {(2022, NET), (2023, GAINS), (2023, LOSSES)}


def test_a_plain_question_gets_the_loss(make_tools):
    tools = make_tools((2023, {GAINS: "100,00", LOSSES: "400,00"}))
    calls = run_plan(plan("savings capital gains 2023", tools.adapter, [2023]), tools)
    assert collect_values(calls) == {"2023:0422-0423": "-300.00"}


@pytest.mark.parametrize("year,losses,declared", [(2015, "369", "371"), (2016, "383", "385")])
def test_a_declared_net_loss_box_fills_the_empty_net_box(year, losses, declared):
    adapter = get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")
    ledger = Ledger(":memory:")
    records = [CasillaRecord(casilla=b, raw_label="x", value=Decimal("400.00"), page=1, section="general",
                             extraction_confidence=1.0) for b in (losses, declared)]
    ledger.add_filing(tax_year=year, filing_type="original", source_file="f.pdf", sha256=str(year),
                      adapter=adapter.name, records=records, chunks=[])
    r = TaxTools(ledger, adapter).get_casilla(year, "capital_gains_savings")
    assert (r["status"], r["value"], r["casilla"]) == ("ok", "-400.00", declared)
    assert [c["casilla"] for c in r["citations"]] == [declared]
    assert any("negative balance" in n for n in r["notes"])
