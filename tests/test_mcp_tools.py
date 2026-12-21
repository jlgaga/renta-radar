from src.ingestion.indexer import ingest_paths
from src.mcp_servers.tax_rag_server import TaxTools
from src.storage.sqlite_db import Ledger


def _tools(adapter, files):
    led = Ledger(":memory:")
    ingest_paths(files, led, adapter)
    return TaxTools(led, adapter)


# --- get_casilla ----------------------------------------------------------------------------
def test_get_casilla_exact_value_with_citation(tools):
    r = tools.get_casilla(2022, "0003")
    assert r["status"] == "ok" and r["value"] == "52340.00"
    (c,) = r["citations"]
    assert c == {"year": 2022, "source_file": "modelo100_2022_synthetic.txt", "page": 1,
                 "casilla": "0003", "raw_label": "Ingresos integros del trabajo",
                 "extraction_confidence": 1.0}


def test_get_casilla_by_alias_english_and_spanish(tools):
    assert tools.get_casilla(2022, "salary")["casilla"] == "0003"
    assert tools.get_casilla(2022, "Letras del Tesoro")["value"] == "640.00"
    assert tools.get_casilla(2022, "T-Bills")["casilla"] == "0033"


def test_negative_values_preserved(tools):
    assert tools.get_casilla(2022, "futures")["value"] == "-1250.00"


def test_not_found_never_guesses(tools):
    assert tools.get_casilla(2010, "0003")["status"] == "not_found"
    assert tools.get_casilla(2022, "9999")["status"] == "not_found"
    assert tools.get_casilla(2022, "crypto")["status"] == "not_found"
    for r in (tools.get_casilla(2010, "0003"), tools.get_casilla(2022, "9999")):
        assert r["citations"] == [] and "value" not in r


def test_ambiguous_alias_lists_candidates(tools):
    r = tools.get_casilla(2022, "cuota")
    assert r["status"] == "ambiguous" and r["citations"] == []
    assert {c["casilla"] for c in r["candidates"]} == {"0595", "0610"}


def test_casilla_drift_alias_and_direct_code(tools):
    assert tools.get_casilla(2022, "work_net_income")["casilla"] == "0022"
    r = tools.get_casilla(2023, "work_net_income")
    assert r["casilla"] == "0025" and r["value"] == "48633.00"
    r = tools.get_casilla(2023, "0022")  # old code, remapped for 2023
    assert r["status"] == "ok" and r["casilla"] == "0025"
    assert any("mapped to 0025" in n for n in r["notes"])


# --- compare_casillas -----------------------------------------------------------------------
def test_compare_deltas_yoy_and_cumulative(tools):
    r = tools.compare_casillas(["cd_interest"], [2023, 2021, 2022])  # order-insensitive
    assert r["status"] == "ok" and r["years"] == [2021, 2022, 2023]
    pts = r["series"][0]["points"]
    assert [p["value"] for p in pts] == ["820.00", "1215.00", "2460.00"]
    assert [p["delta"] for p in pts] == [None, "395.00", "1245.00"]
    assert [p["yoy_pct"] for p in pts] == [None, "48.17", "102.47"]
    assert [p["cumulative_pct"] for p in pts] == [None, "48.17", "200.00"]
    assert len(r["citations"]) == 3


def test_compare_handles_drifted_casilla_across_years(tools):
    pts = tools.compare_casillas(["work_net_income"], [2022, 2023])["series"][0]["points"]
    assert [p["casilla"] for p in pts] == ["0022", "0025"]
    assert pts[1]["delta"] == "3097.20"


def test_compare_negative_base_uses_abs_denominator(tools):
    pts = tools.compare_casillas(["futures"], [2021, 2022, 2023])["series"][0]["points"]
    # 480 -> -1250 -> 1900
    assert pts[1]["delta"] == "-1730.00" and pts[1]["yoy_pct"] == "-360.42"
    assert pts[2]["delta"] == "3150.00" and pts[2]["yoy_pct"] == "252.00"


def test_compare_zero_and_missing_are_safe(adapter, write_filing):
    files = [write_filing("y1.txt", 2020, {"0003": "0,00"}),
             write_filing("y2.txt", 2021, {"0003": "0,00"}),
             write_filing("y3.txt", 2022, {"0003": "500,00"}),
             write_filing("y5.txt", 2024, {"0003": "700,00"})]
    t = _tools(adapter, files)
    r = t.compare_casillas(["0003"], [2020, 2021, 2022, 2023, 2024])
    p = r["series"][0]["points"]
    assert p[1]["yoy_pct"] == "0.00"                       # 0 -> 0
    assert p[2]["delta"] == "500.00" and p[2]["yoy_pct"] is None and p[2]["cumulative_pct"] is None
    assert p[3]["status"] == "not_found" and p[3]["value"] is None  # missing year
    assert p[4]["value"] == "700.00" and p[4]["delta"] is None and p[4]["yoy_pct"] is None  # chain broken
    assert p[4]["cumulative_pct"] is None                  # baseline is zero -> undefined
    assert any("zero base" in n for n in r["notes"])


def test_compare_ambiguous_and_not_found(tools):
    assert tools.compare_casillas(["cuota"], [2021, 2022])["status"] == "ambiguous"
    assert tools.compare_casillas(["9999"], [2021])["status"] == "not_found"
    r = tools.compare_casillas(["salary", "9999"], [2021, 2022])
    assert r["status"] == "ok" and r["series"][1]["status"] == "not_found"


# --- effective rate / reconcile -------------------------------------------------------------
def test_effective_tax_rate(tools):
    r = tools.calculate_effective_tax_rate(2023)
    assert r["status"] == "ok"
    by = {x["name"]: x for x in r["rates"]}
    eff = by["effective_rate_on_taxable_base"]
    assert eff["numerator"] == "12411.97" and eff["denominator"] == "54548.40"
    assert eff["rate_pct"] == "22.75"
    assert by["withholding_rate_on_gross_work_income"]["rate_pct"] == "19.00"
    assert {c["casilla"] for c in r["citations"]} >= {"0610", "0435", "0460", "0596", "0003"}


def test_effective_tax_rate_missing_year_and_inputs(adapter, write_filing):
    t = _tools(adapter, [write_filing("a.txt", 2022, {"0610": "100,00", "0435": "0,00", "0460": "0,00"})])
    assert t.calculate_effective_tax_rate(2018)["status"] == "not_found"
    r = t.calculate_effective_tax_rate(2022)
    assert r["status"] == "not_found"  # zero denominator + missing withholding inputs
    st = {x["name"]: x["status"] for x in r["rates"]}
    assert st == {"effective_rate_on_taxable_base": "error", "withholding_rate_on_gross_work_income": "not_found"}


def test_reconcile_passes_on_clean_sample(tools):
    for y in (2021, 2022, 2023):
        r = tools.reconcile_filing(y)
        assert r["status"] == "ok" and r["all_passed"], r["discrepancies"]
        assert r["skipped"] == [] and r["citations"]


def test_reconcile_flags_discrepancy(adapter, write_filing):
    vals = {"0003": "1.000,00", "0022": "870,00", "0435": "870,00", "0027": "10,00",
            "0029": "0,00", "0033": "0,00", "0338": "0,00", "0347": "0,00",
            "0460": "12,50",  # should be 10.00
            "0595": "200,00", "0610": "210,00",  # liquida > integra
            "0596": "190,00", "0695": "20,00"}
    r = _tools(adapter, [write_filing("a.txt", 2022, vals)]).reconcile_filing(2022)
    failed = {d["rule"]: d for d in r["discrepancies"]}
    assert set(failed) == {"savings_base_composition", "net_tax_not_above_gross_tax"}
    assert failed["savings_base_composition"]["difference"] == "2.50"
    assert not r["all_passed"]


def test_reconcile_skips_when_inputs_missing(adapter, write_filing):
    r = _tools(adapter, [write_filing("a.txt", 2022, {"0003": "1,00"})]).reconcile_filing(2022)
    assert r["status"] == "ok" and len(r["skipped"]) == 4 and r["discrepancies"] == []
    assert _tools(adapter, []).reconcile_filing(2022)["status"] == "not_found"


# --- search ---------------------------------------------------------------------------------
def test_search_filings_lexical_with_filters_and_citations(tools):
    r = tools.search_filings("Letras del Tesoro", year=2022)
    assert r["status"] == "ok" and r["hits"][0]["year"] == 2022
    assert r["citations"][0]["source_file"] == "modelo100_2022_synthetic.txt"
    assert r["hits"][0]["casillas"] and any("lexical" in n for n in r["notes"])
    assert tools.search_filings("Letras", casilla="0033")["hits"]
    assert tools.search_filings("zzzzqqqq")["status"] == "not_found"


def test_mcp_server_exposes_tools_end_to_end(tools):
    import asyncio

    from fastmcp import Client, FastMCP

    from src.mcp_servers.tax_rag_server import register_tools

    mcp = register_tools(FastMCP("t"), tools)

    async def go():
        async with Client(mcp) as c:
            names = {t.name for t in await c.list_tools()}
            res = await c.call_tool("get_casilla", {"year": 2022, "casilla_or_alias": "0003"})
            return names, res.data

    names, data = asyncio.run(go())
    assert {"get_casilla", "compare_casillas", "calculate_effective_tax_rate",
            "reconcile_filing"} <= names
    assert data["status"] == "ok" and data["value"] == "52340.00"
