"""Capital income and capital gains: every mapped box is checked against AEAT's name for that year."""
import pytest

from src.adapters import get_adapter
from src.client.planner import plan
from src.config import ROOT

# (term, first year mapped, words every official name must contain; "|" separates alternatives)
CONCEPTS = [
    ("subsidised interest", 2012, "bonificaci"),
    ("other financial assets", 2012, "otros activos financieros"),
    ("life insurance income", 2012, "seguro"),
    ("annuity income", 2012, "imposici"),
    ("subordinated debt income", 2015, "subordinada"),
    ("long term savings plan income", 2015, "ahorro"),
    ("gross savings capital income", 2012, "ingresos íntegros"),
    ("deductible capital expenses", 2012, "gastos"),
    ("savings capital income", 2012, "rendimiento neto reducido|suma de rendimientos"),
    ("general capital income", 2012, "rendimiento neto reducido|suma de rendimientos"),
    ("capital income withholding", 2012, "capital mobiliario"),
    ("fund gains", 2017, "ganancias"),
    ("fund losses", 2017, "pérdidas"),
    ("share gains", 2017, "ganancias"),
    ("share losses", 2017, "pérdidas"),
    ("subscription rights gains", 2017, "suscripci"),
    ("other asset gains", 2017, "otros elementos"),
    ("other asset losses", 2017, "otros elementos"),
    ("real estate gains", 2022, "inmuebles"),
    ("real estate losses", 2022, "inmuebles"),
    ("crypto gains", 2022, "monedas virtuales"),
    ("crypto losses", 2022, "monedas virtuales"),
    ("gambling gains", 2017, "juegos"),
    ("prize gains", 2017, "premios"),
    ("savings capital gains", 2012, "saldo neto"),
    ("general capital gains", 2012, "saldo neto"),
    ("net savings capital income", 2012, "rendimiento neto"),
    ("capital income balance", 2012, "saldo"),
    ("capital gains withholding", 2012, "ganancias patrimoniales"),
    ("total savings gains", 2012, "ganancias"),
    ("total savings losses", 2012, "pérdidas"),
]


@pytest.fixture(scope="module")
def real():
    return get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")


@pytest.mark.parametrize("term,first,words", CONCEPTS)
def test_box_has_the_official_name_every_year(real, term, first, words):
    for year in range(2012, 2026):
        res = real.resolve(term, year)
        if year < first and not (term.startswith("fund") and year == 2012):  # 2012 has a single total too
            assert res.status == "not_found", (year, res)
            continue
        assert res.status == "ok", (year, res)
        name = real.official_name(res.casillas[0], year).lower()
        # 2020+ dictionary names carry no section, so a few are only "saldo neto positivo ..."
        assert any(w in name for w in words.split("|")), (year, res.casillas[0], name)


@pytest.mark.parametrize("question,aliases", [
    ("incremento patrimonial 2023", ["capital_gains_savings", "capital_gains_general"]),
    ("ganancias patrimoniales 2023", ["capital_gains_savings", "capital_gains_general"]),
    ("capital gains 2023", ["capital_gains_savings", "capital_gains_general"]),
    ("rendimientos del capital mobiliario 2023", ["capital_income_savings", "capital_income_general"]),
    ("capital income 2023", ["capital_income_savings", "capital_income_general"]),
    ("ganancias en acciones 2023", ["equities_gains_total"]),
])
def test_broad_question_shows_both_savings_and_general_base(real, question, aliases):
    assert plan(question, real, [2023]).queries == aliases
