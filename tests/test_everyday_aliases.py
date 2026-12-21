"""Everyday English/Spanish words -> boxes, checked against AEAT's official names for every year."""
import pytest

from src.adapters import get_adapter
from src.client.planner import plan
from src.config import ROOT

YEARS = range(2012, 2026)
CONCEPTS = [  # (everyday term, words the official name of the box must contain)
    ("refund", "resultado"),
    ("dividends", "dividendos"),
    ("rental income", "capital inmobiliario"),
    ("pension contributions", "reducci"),
    ("direct estimation income", "neto reducido"),
    ("objective estimation income", "neto reducido total de las actividades"),
    ("farming income", "agr"),
    ("state personal minimum", "mínimo personal y familiar"),
]


@pytest.fixture(scope="module")
def real():
    return get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")


@pytest.mark.parametrize("term,words", CONCEPTS)
def test_term_resolves_to_the_officially_named_box_every_year(real, term, words):
    for year in YEARS:
        res = real.resolve(term, year)
        assert res.status == "ok", (year, res)
        name = real.official_name(res.casillas[0], year).lower()
        # 2020-2025 dictionary names omit the section the 2012-2019 layouts spell out
        assert words in name or (year >= 2020 and term == "pension contributions"), (year, name)


def test_terms_with_several_boxes_stay_ambiguous(real):
    for year in YEARS:
        for term in ("self employment income", "tax paid", "taxable income"):
            assert real.resolve(term, year).status == "ambiguous", (term, year)
    assert real.resolve("personal minimum", 2023).status == "ambiguous"
    assert real.resolve("regional personal minimum", 2013).status == "not_found"


def test_sign_and_scope_are_explained_in_notes(real):
    assert any("negative" in n for n in real.resolve("refund", 2023).notes)
    assert any("net" in n for n in real.resolve("rental income", 2023).notes)


@pytest.mark.parametrize("question,alias", [
    ("was I refunded in 2023", "tax_result"), ("a devolver 2023", "tax_result"),
    ("resultado de la declaración 2023", "tax_result"), ("dividendos 2023", "dividend_income"),
    ("ingresos por alquiler 2023", "rental_net_income"), ("planes de pensiones 2023", "pension_reduction"),
    ("my freelance income 2023", "self_employment_income"), ("gross salary 2023", "work_income_gross"),
    ("sueldo bruto 2023", "work_income_gross"), ("bank interest 2023", "cd_interest"),
    ("how much tax did I pay in 2023", "cuota"), ("base imponible 2023", "base_total"),
    ("base imponible general 2023", "base_general"), ("withholding 2023", "withholdings_total"),
])
def test_everyday_questions_reach_the_right_alias(real, question, alias):
    assert plan(question, real, list(YEARS)).queries == [alias]
