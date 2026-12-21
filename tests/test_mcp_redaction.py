"""MCP results go to whichever agent connects, possibly a cloud one: no filing text by default."""
import asyncio
import json

from fastmcp import Client, FastMCP

from src.ingestion.indexer import ingest_paths
from src.mcp_servers.tax_rag_server import TaxTools, register_tools
from src.storage.sqlite_db import Ledger

CALLS = [
    ("get_casilla", {"year": 2022, "casilla_or_alias": "0003"}),
    ("find_casillas", {"year": 2022, "query": "rendimientos trabajo"}),
    ("compare_casillas", {"casillas_or_aliases": ["0003"], "years": [2022]}),
    ("summarize_casillas", {"casillas_or_aliases": ["0003"], "years": [2022]}),
    ("calculate_effective_tax_rate", {"year": 2022}),
    ("reconcile_filing", {"year": 2022}),
    ("search_filings", {"query": "canario"}),
]
TEXT = """MODELO 100 - IRPF
EJERCICIO 2022 - DECLARACION ORIGINAL

CANARIO SECCION
[0003] Canario etiqueta del trabajo ........................ 1.234,56
"""


def _run(adapter, tmp_path, **kwargs) -> dict[str, str]:
    path = tmp_path / "canario_fichero.txt"
    path.write_text(TEXT, encoding="utf-8")
    ledger = Ledger(":memory:")
    ingest_paths([path], ledger, adapter)
    mcp = register_tools(FastMCP("t"), TaxTools(ledger, adapter), **kwargs)

    async def go():
        async with Client(mcp) as c:
            return {n: json.dumps((await c.call_tool(n, a)).data) for n, a in CALLS}

    try:
        return asyncio.run(go())
    finally:
        ledger.close()


def test_no_filing_text_leaves_the_server(adapter, tmp_path):
    out = _run(adapter, tmp_path)
    for name, blob in out.items():
        assert "canario" not in blob.casefold(), name
    cite = json.loads(out["get_casilla"])["citations"][0]
    assert (cite["year"], cite["page"], cite["casilla"]) == (2022, 1, "0003")
    assert cite["source_file"] == "modelo100_2022"


def test_filing_text_can_be_allowed_for_a_local_agent(adapter, tmp_path):
    out = _run(adapter, tmp_path, filing_text=True)
    assert "canario" in out["search_filings"].casefold()
    assert "canario_fichero.txt" in out["get_casilla"]
