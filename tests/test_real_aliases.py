import pytest

from src.adapters import get_adapter
from src.config import ROOT
from src.ingestion.indexer import ingest_paths
from src.mcp_servers.tax_rag_server import TaxTools
from src.storage.sqlite_db import Ledger


@pytest.fixture
def real():
    return get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")


def test_every_year_resolves_to_one_box_of_the_right_width(real):
    for year in range(2012, 2026):
        res = real.resolve("salario", year)
        assert res.status == "ok" and len(res.casillas[0]) == (3 if year <= 2016 else 4)
        assert real.resolve("bonos", year).status == "not_found"
        assert real.resolve("cuota integra", year).status == "ambiguous"


def test_no_guessing_outside_mapped_years_or_across_reused_numbers(real):
    assert real.resolve("salario", 2011).status == "not_found"
    assert real.resolve("salario", 2026).status == "not_found"
    # 0435 is the savings base in 2017 and the general base from 2018
    assert real.resolve("base del ahorro", 2017).casillas == ("0435",)
    assert real.resolve("base imponible general", 2018).casillas == ("0435",)
    assert real.remap("0435", 2016) is None


# (plain net work income, reduced net work income, salary withholding), from AEAT's published files
OFFICIAL = {
    2012: ("015", "021", "742"), 2013: ("015", "020", "512"), 2014: ("016", "021", "590"),
    2015: ("019", "022", "533"), 2016: ("019", "021", "538"), 2017: ("0021", "0023", "0558"),
    **{y: ("0022", "0025", "0596") for y in range(2018, 2026)},
}


@pytest.mark.parametrize("year", sorted(OFFICIAL))
def test_work_income_and_withholding_boxes_match_official_files(real, year):
    got = tuple(real.resolve(t, year).casillas for t in
                ("net salary", "reduced net salary", "salary withholding"))
    assert got == tuple((box,) for box in OFFICIAL[year])


def test_withholding_rate_uses_salary_withholding_only(real):
    rate = {r.name: r for r in real.rate_specs()}["withholding_rate_on_gross_work_income"]
    assert rate.numerator == ("salary_withholding",)


# a 2023 filing shaped like a real form: the general base holds more than work income
REAL_2023 = {
    "0025": "30.000,00", "0435": "31.500,00", "0460": "200,00",
    "0545": "3.000,00", "0546": "3.100,00", "0570": "2.900,00", "0571": "2.950,00",
    "0587": "5.850,00", "0609": "6.000,00", "0610": "-150,00",
}


def _reconcile(real, write_filing, values):
    ledger = Ledger(":memory:")
    ingest_paths([write_filing("r.txt", 2023, values)], ledger, real)
    return TaxTools(ledger, real).reconcile_filing(2023)


def test_reconcile_holds_on_a_real_shaped_filing(real, write_filing):
    r = _reconcile(real, write_filing, REAL_2023)
    assert r["all_passed"], r["discrepancies"]
    assert [c["rule"] for c in r["checks"]] == [
        "net_tax_not_above_gross_tax_state", "net_tax_not_above_gross_tax_regional",
        "result_equals_net_tax_minus_withholdings"]
    assert r["skipped"] == []


def test_reconcile_flags_regional_net_tax_above_gross(real, write_filing):
    r = _reconcile(real, write_filing, {**REAL_2023, "0571": "3.200,00"})
    assert [d["rule"] for d in r["discrepancies"]] == ["net_tax_not_above_gross_tax_regional"]


@pytest.mark.parametrize("year", range(2012, 2026))
def test_state_and_regional_tax_boxes_match_official_names(real, year):
    for kind, word in (("integra", "íntegra"), ("liquida", "líquida")):
        for part, official in (("estatal", "estatal"), ("autonomica", "autonómica")):
            res = real.resolve(f"cuota {kind} {part}", year)
            assert res.status == "ok"
            name = real.official_name(res.casillas[0], year).lower()
            assert f"cuota {word} {official}" in name and "incrementada" not in name
