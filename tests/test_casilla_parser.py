from decimal import Decimal

import pytest

from src.ingestion.casilla_parser import parse_amount, parse_casillas, scan_casillas
from src.ingestion.pdf_extractor import extract_pages
from tests.conftest import SAMPLES


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("52.340,00", "52340.00"),
        ("-1.250,00", "-1250.00"),
        ("(1.250,00)", "-1250.00"),
        ("1.250,00-", "-1250.00"),
        ("905,25", "905.25"),
        ("1234.56", "1234.56"),
        ("1.234", "1234"),
        ("0,00", "0.00"),
        ("12 €", "12"),
    ],
)
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == Decimal(expected)


def test_parse_amount_rejects_garbage():
    with pytest.raises(ValueError):
        parse_amount("abc")


def test_parses_sample_with_provenance():
    pages = extract_pages(SAMPLES / "modelo100_2022_synthetic.txt")
    recs = {r.casilla: r for r in parse_casillas(pages)}
    assert len(recs) == 24
    assert recs["0003"].value == Decimal("52340.00")
    assert recs["0003"].page == 1 and recs["0003"].section == "rendimientos_del_trabajo"
    assert recs["0347"].value == Decimal("-1250.00") and recs["0347"].page == 2
    assert recs["0347"].section == "ganancias_y_perdidas_patrimoniales"
    assert recs["0003"].extraction_confidence == 1.0
    assert "Ingresos" in recs["0003"].raw_label


def test_year_lines_and_ids_are_not_casillas():
    pages = ["EJERCICIO 2022 - DECLARACION ORIGINAL\nNIF: 00000000T\n2022 Algo 1.000,00"]
    assert parse_casillas(pages) == []


def test_loose_line_has_lower_confidence_and_identical_duplicate_is_merged():
    pages = ["0003 Ingresos del trabajo 1.000,00\n[0003] Otro ........ 1.000,00"]
    (rec,) = parse_casillas(pages)
    assert rec.value == Decimal("1000.00") and rec.extraction_confidence == 0.7


def test_aeat_layout_amount_before_box_number():
    pages = ["Retribuciones dinerarias 52.340,00 0003\nSaldo neto [(0316)-(0317)] -1.250,00 0424\n"
             "Casilla alta 7,50 2024\nTexto sin importe 0100\nFecha 01-01-2024 (1) s/n 2024"]
    recs = {r.casilla: r for r in parse_casillas(pages)}
    assert set(recs) == {"0003", "0424", "2024"}
    assert recs["0003"].value == Decimal("52340.00") and recs["0003"].raw_label == "Retribuciones dinerarias"
    assert recs["0424"].value == Decimal("-1250.00") and recs["0003"].extraction_confidence == 0.9


def test_repeated_box_with_different_values_is_omitted_and_reported():
    records, conflicts = scan_casillas(["Venta A 10,00 0328\nVenta B 20,00 0328\nTotal 30,00 0400"])
    assert [r.casilla for r in records] == ["0400"] and conflicts == ["0328"]


COVER = "AGENCIA\nMODELO\nxx\n100\n"


@pytest.mark.parametrize(
    "later,year",
    [
        (["Ejercicio\n2018\ntexto", "Ejercicio 2015. Saldo 1.000,00 0001\nBorrador del ejercicio 2019"], 2018),
        (["Ejercicio 2021\nx"], 2021),
        (["x\n2017\ny"] * 3, 2017),
        (["x\n2017\ny"] * 2, None),  # too few pages to be a running header
        (["Ejercicio 2020", "Ejercicio 2021"], None),  # headers disagree: never guess
    ],
)
def test_split_cover_header_takes_year_from_page_headers(adapter, later, year):
    header = adapter.detect_header(COVER, later)
    assert (header.tax_year if header else None) == year


def test_three_digit_boxes_only_for_old_years(adapter):
    row = "Rendimiento 1.000,00 620"
    old = adapter.parse([COVER, f"Ejercicio\n2015\n{row}"])
    assert [(r.casilla, r.value, r.page) for r in old.records] == [("620", Decimal("1000.00"), 2)]
    assert adapter.parse([COVER, f"Ejercicio\n2018\n{row}"]).records == []
    assert adapter.resolve("620", 2015).casillas == ("620",)
