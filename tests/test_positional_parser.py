from decimal import Decimal

from src.ingestion.pdf_extractor import TextItem
from src.ingestion.positional_parser import UNNAMED, scan_positions
from src.storage.sqlite_db import Ledger


def box(code, x, y):
    return TextItem(x, y, code, "/Form")


def amt(text, x, y):
    return TextItem(x, y, text, "/Filled")


def page3(*items):
    return [[], [], list(items)]


def test_matches_box_to_the_left_and_ignores_double_drawn_boxes():
    recs, conflicts, unmatched = scan_positions(
        page3(box("001", 468, 746), box("001", 468.2, 746.1), box("002", 192, 722),
              amt("1.234,56", 521, 744), amt("-10,00", 241, 720))
    )
    assert {r.casilla: r.value for r in recs} == {"001": Decimal("1234.56"), "002": Decimal("-10.00")}
    assert recs[0].page == 3 and recs[0].extraction_confidence == 0.6
    assert conflicts == [] and unmatched == 0


def test_unclear_pairings_are_left_out():
    cases = [
        (box("001", 400, 746), amt("1,00", 521, 744)),  # too far: another column
        (box("001", 468, 760), amt("1,00", 521, 744)),  # another row
        (box("001", 468, 746), box("002", 462, 746), amt("1,00", 521, 744)),  # two candidates
        (box("001", 468, 746), amt("1,00", 500, 744), amt("2,00", 530, 744)),  # one box, two amounts
    ]
    for items in cases:
        recs, _, unmatched = scan_positions(page3(*items))
        assert recs == [] and unmatched >= 1


def test_repeated_box_with_different_values_and_early_pages_are_omitted():
    row = [box("341", 192, 694), amt("1,00", 245, 692), box("341", 285, 694), amt("2,00", 338, 692)]
    assert scan_positions(page3(*row))[:2] == ([], ["341"])
    assert scan_positions([row, row])[:2] == ([], [])


def test_adapter_uses_positions_only_for_old_years(adapter):
    layout = page3(box("001", 468, 746), amt("5,00", 521, 744))
    cover = "MODELO\n100\n"
    old = adapter.parse([cover, "Ejercicio\n2013"], lambda: layout)
    assert [(r.casilla, r.value) for r in old.records] == [("001", Decimal("5.00"))]
    assert adapter.parse([cover, "Ejercicio\n2015"], lambda: layout).records == []


def text(value, x, y, font="/Form"):
    return TextItem(x, y, value, font)


def test_names_come_from_printed_text_including_wrapped_lines():
    recs = scan_positions(page3(
        text("Intereses de cuentas y", 60, 757), text("depósitos ......", 60, 746), box("022", 468, 746),
        amt("1,00", 521, 744), text("PEREZ", 100, 746, "/Filled"),
        text("....", 60, 700), box("023", 468, 700), amt("2,00", 521, 698),
    ))[0]
    assert {r.casilla: r.raw_label for r in recs} == {"022": "Intereses de cuentas y depósitos", "023": UNNAMED}


def test_relabel_only_names_placeholder_rows_with_matching_value(tmp_path):
    named = scan_positions(page3(text("Sueldos", 60, 746), box("001", 468, 746), amt("1,00", 521, 744)))[0]
    old = scan_positions(page3(box("001", 468, 746), amt("1,00", 521, 744)))[0]
    ledger = Ledger(tmp_path / "x.db")
    ledger.add_filing(tax_year=2013, filing_type="original", source_file="a.pdf", sha256="s", adapter="m",
                      records=old, chunks=[])
    assert ledger.relabel("s", named, UNNAMED) == 1
    assert ledger.get_fact(2013, "001").raw_label == "Sueldos"
    assert ledger.relabel("s", named, UNNAMED) == 0
    ledger.close()


def test_box_number_drawn_in_one_run_with_its_label_is_still_a_box():
    # some forms emit "020Net reduced income" as a single run at the box's position
    pages = page3(TextItem(469.0, 500.0, "020Rendimiento neto reducido", "/Bold"), amt("1.234,00", 516.0, 498.0))
    records, conflicts, unmatched = scan_positions(pages)
    assert [(r.casilla, r.value, r.raw_label) for r in records] == [
        ("020", Decimal("1234.00"), "Rendimiento neto reducido")]
    assert conflicts == [] and unmatched == 0


def test_longer_numbers_followed_by_words_are_not_split_into_a_box():
    pages = page3(TextItem(469.0, 500.0, "2014Ejercicio", "/Bold"), amt("1.234,00", 516.0, 498.0))
    assert scan_positions(pages)[0] == []
