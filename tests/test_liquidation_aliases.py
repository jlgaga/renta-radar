"""Pension reductions, taxable bases, minimums and average rates, checked against official names."""
import pytest

from src.adapters import get_adapter
from src.client.planner import plan
from src.config import ROOT
from src.ingestion.indexer import ingest_paths
from src.mcp_servers.tax_rag_server import TaxTools
from src.storage.sqlite_db import Ledger

# (term, years mapped, words every official name must contain)
ALL = tuple(range(2012, 2026))
FROM_2015 = tuple(range(2015, 2026))
CONCEPTS = [
    ("pension contributions paid", tuple(y for y in ALL if y != 2021), ("aportaciones",)),
    ("employer pension contributions", tuple(range(2021, 2026)), ("contribuciones empresariales",)),
    ("pension eligible amount", ALL, ("importes con derecho",)),
    ("spouse pension contributions", ALL, ("derecho", "reducción")),
    ("joint filing reduction", ALL, ("tributación conjunta",)),
    ("general net taxable base", ALL, ("base liquidable general",)),
    ("savings net taxable base", ALL, ("base liquidable del ahorro",)),
    ("state net tax", ALL, ("cuota líquida estatal",)),
    ("regional net tax", ALL, ("cuota líquida autonómica",)),
    ("state taxpayer minimum", ALL, ("contribuyente",)),
    ("regional taxpayer minimum", ALL, ("contribuyente", "autonóm")),
    ("state descendants minimum", ALL, ("descendientes",)),
    ("regional ascendants minimum", ALL, ("ascendientes", "autonóm")),
    ("state disability minimum", ALL, ("discapacidad",)),
    ("state average rate", FROM_2015, ("medio", "general", "estatal")),
    ("regional average rate", FROM_2015, ("medio", "general", "autonóm")),
    ("state average savings rate", FROM_2015, ("medio", "ahorro", "estatal")),
    ("regional average savings rate", FROM_2015, ("medio", "ahorro", "autonóm")),
]


@pytest.fixture(scope="module")
def real():
    return get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")


@pytest.mark.parametrize("term,years,words", CONCEPTS)
def test_box_has_the_official_name(real, term, years, words):
    for year in ALL:
        res = real.resolve(term, year)
        if year not in years:
            assert res.status == "not_found", (year, res)
            continue
        assert res.status == "ok", (year, res)
        name = real.official_name(res.casillas[0], year).lower()
        for word in words:
            # the 2020+ dictionary names "derecho a reducción" for the spouse total only as "con derecho"
            assert word in name, (year, res.casillas[0], name)


@pytest.mark.parametrize("question,aliases", [
    ("mínimo del contribuyente 2023", ["taxpayer_minimum_state", "taxpayer_minimum_regional"]),
    ("tipo medio estatal 2023", ["average_rate_state", "average_rate_state_savings"]),
    ("tipo medio autonómico 2023", ["average_rate_regional", "average_rate_regional_savings"]),
    ("average tax rate 2023", ["average_rate_state", "average_rate_regional",
                               "average_rate_state_savings", "average_rate_regional_savings"]),
    ("base liquidable 2023", ["base_liquidable_general", "base_liquidable_ahorro"]),
    ("reducciones por aportaciones a sistemas de previsión social 2023", ["pension_reduction"]),
    ("cuota líquida estatal 2023", ["cuota_liquida_estatal"]),
])
def test_questions_reach_the_boxes(real, question, aliases):
    p = plan(question, real, [2023])
    assert (p.intent, p.queries) == ("get", aliases)


def test_effective_rate_is_still_computed(real):
    assert plan("effective tax rate 2023", real, [2023]).intent == "rate"


def test_average_rate_is_a_percentage_not_money(real, write_filing):
    led = Ledger(":memory:")
    ingest_paths([write_filing("f.txt", 2023, {"0534": "12,34", "0505": "100,00"})], led, real)
    tools = TaxTools(led, real)
    assert tools.get_casilla(2023, "state average rate")["currency"] == "%"
    assert tools.get_casilla(2023, "0505")["currency"] == "EUR"
    assert any("percent" in n for n in tools.compare_casillas(["state average rate"], [2023])["notes"])
    led.close()


def test_words_inside_a_box_name_do_not_ask_for_a_summary(real):
    for question in ("mínimo del contribuyente 2020 a 2023", "suma de ganancias patrimoniales 2020 a 2023",
                     "tipo medio estatal 2020 a 2023"):
        assert plan(question, real, [2020, 2021, 2022, 2023]).intent == "compare", question


def test_percentages_are_averaged_but_not_added_up(real, write_filing):
    led = Ledger(":memory:")
    ingest_paths([write_filing("a.txt", 2022, {"0534": "10,00"}), write_filing("b.txt", 2023, {"0534": "11,01"})],
                 led, real)
    res = TaxTools(led, real).summarize_casillas(["state average rate"], [2022, 2023])
    s = res["series"][0]
    assert (s["total"], s["average"], s["unit"]) == (None, "10.51", "%")
    assert any("not weighted" in n for n in res["notes"])
    led.close()
