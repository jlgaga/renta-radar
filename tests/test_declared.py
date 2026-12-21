"""A year the user says had no sales shows zero gains, marked as theirs and never over the form."""
from decimal import Decimal

import pytest

from src.adapters import get_adapter
from src.adapters.base import CasillaRecord
from src.config import load_declared
from src.mcp_servers.tax_rag_server import TaxTools
from src.storage.sqlite_db import Ledger
from tests.conftest import ROOT


def tools_with(boxes: dict[str, str], no_sales=(2013,)) -> TaxTools:
    adapter = get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")
    ledger = Ledger(":memory:")
    records = [CasillaRecord(casilla=b, raw_label="x", value=Decimal(v), page=1, section="general",
                             extraction_confidence=1.0) for b, v in boxes.items()]
    ledger.add_filing(tax_year=2013, filing_type="original", source_file="f.pdf", sha256="s",
                      adapter=adapter.name, records=records, chunks=[])
    return TaxTools(ledger, adapter, no_sales=no_sales)


def test_no_sales_gives_zero_gains_and_withholding_marked_as_declared_by_the_user():
    t = tools_with({"999": "1.00"})
    for alias in ("capital_gains_savings", "capital_gains_withholding"):
        r = t.get_casilla(2013, alias)
        assert (r["status"], r["value"], r["casilla"]) == ("ok", "0.00", "declared")
        assert r["citations"][0]["source_file"] == "declared.yaml"
        assert any("declared by you" in n for n in r["notes"])


def test_without_the_declaration_it_stays_not_found():
    assert tools_with({"999": "1.00"}, no_sales=()).get_casilla(2013, "capital_gains_savings")["status"] == "not_found"


def test_a_box_number_is_never_answered_from_the_declaration():
    code = tools_with({}).adapter.resolve("capital_gains_savings", 2013).casillas[0]
    assert tools_with({"999": "1.00"}).get_casilla(2013, code)["status"] == "not_found"


def test_sales_boxes_in_the_form_override_the_declaration():
    adapter = tools_with({}).adapter
    losses = adapter.resolve("savings_losses_sum", 2013).casillas[0]
    t = tools_with({losses: "5.00"})
    assert t.get_casilla(2013, "capital_gains_savings")["status"] == "not_found"


def test_declarations_are_read_from_the_private_data_folder(tmp_path):
    assert load_declared(tmp_path / "declared.yaml") == ()
    (tmp_path / "declared.yaml").write_text("no_sales: [2013]\n", encoding="utf-8")
    assert load_declared(tmp_path / "declared.yaml") == (2013,)


def boxes_2013(base: str, income: str = "300.00", **extra: str) -> TaxTools:
    adapter = tools_with({}).adapter
    code = lambda alias: adapter.resolve(alias, 2013).casillas[0]  # noqa: E731
    found = {code("base_ahorro"): base, code("capital_income_savings_net"): income}
    return tools_with(found | {code(a): v for a, v in extra.items()}, no_sales=())


def test_the_form_shows_no_sales_when_no_sales_box_and_the_savings_base_is_only_capital_income():
    r = boxes_2013("300.00").get_casilla(2013, "capital_gains_savings")
    assert (r["status"], r["value"], r["casilla"]) == ("ok", "0.00", "inferred")
    assert len(r["citations"]) == 2 and any("worked out from the form" in n for n in r["notes"])
    assert boxes_2013("300.00").get_casilla(2013, "capital_gains_withholding")["value"] == "0.00"


@pytest.mark.parametrize("tools", [
    lambda: boxes_2013("450.00"),  # something else is in the savings base
    lambda: boxes_2013("300.00", savings_losses_sum="5.00"),
    lambda: boxes_2013("300.00", capital_gains_general="5.00"),  # a short-term sale, taxed elsewhere
    lambda: tools_with({"999": "1.00"}, no_sales=()),  # no base to check against
])
def test_any_doubt_leaves_it_not_found(tools):
    assert tools().get_casilla(2013, "capital_gains_savings")["status"] == "not_found"
