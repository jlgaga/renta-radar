"""Official AEAT box names: year-aware lookup and search by name. Synthetic amounts only."""
import pytest

from src.adapters import get_adapter
from src.client.cli import llm_payload, strip_filing_text
from src.client.planner import overall_status, plan, run_plan
from src.client.render import render_calls, render_sources
from src.config import ROOT
from src.ingestion.indexer import ingest_paths
from src.mcp_servers.tax_rag_server import TaxTools
from src.storage.sqlite_db import Ledger


@pytest.fixture
def real():
    return get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")


@pytest.fixture
def real_tools(real, write_filing):
    led = Ledger(":memory:")
    ingest_paths([write_filing("f.txt", 2023, {"0029": "100,00", "0435": "200,00"})], led, real)
    yield TaxTools(led, real)
    led.close()


def test_every_year_has_names_and_they_follow_the_year(real):
    for year in range(2012, 2026):
        net = real.resolve("net salary", year).casillas[0]
        assert "neto" in real.official_name(net, year).lower(), year
    assert "ahorro" in real.official_name("0435", 2017).lower()
    assert "general" in real.official_name("0435", 2018).lower()
    assert real.official_name("0029", 2011) == ""


def test_demo_catalogue_has_no_official_names(adapter):
    assert adapter.official_name("0029", 2023) == "" and adapter.search_names("dividendos", 2023) == []


def test_search_names_ignores_accents_plurals_and_filler(real):
    boxes = [b for b, _ in real.search_names("what were my dividendos in 2023", 2023)]
    assert "0029" in boxes
    assert real.search_names("how much was it in 2023", 2023) == []


def test_question_by_name_lists_stored_boxes_with_values_and_sources(real_tools):
    calls = run_plan(plan("participación en fondos propios 2023", real_tools.adapter, [2023]), real_tools)
    assert calls[0].name == "find_casillas" and overall_status(calls) == "ok"
    assert [(m["casilla"], m["value"]) for m in calls[0].result["matches"] if m["value"]] == [("0029", "100.00")]
    assert "0029" in render_calls(calls) and "100.00" in render_calls(calls)
    assert "casilla 0029" in render_sources(calls)


def test_name_that_matches_nothing_stored_is_not_found(real_tools):
    calls = run_plan(plan("arrendamientos 2023", real_tools.adapter, [2023]), real_tools)
    assert overall_status(calls) == "not_found" and calls[0].result["citations"] == []


def test_value_lookup_shows_official_name_which_public_mode_keeps(real_tools):
    calls = run_plan(plan("casilla 0029 2023", real_tools.adapter, [2023]), real_tools)
    sent = strip_filing_text(llm_payload(calls))[0]["result"]
    assert "Dividendos" in sent["official_name"] and "label" not in sent
