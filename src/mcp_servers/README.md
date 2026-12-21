# src/mcp_servers

`tax_rag_server.py` — FastMCP server (stdio) and the plain `TaxTools` class behind it.

| Tool | Purpose |
|---|---|
| `find_casillas(query, year)` | boxes whose official name matches, with stored values |
| `summarize_casillas(casillas_or_aliases, years)` | total, average, highest, lowest + citations |
| `get_casilla(year, casilla_or_alias)` | exact value + citation |
| `compare_casillas(casillas_or_aliases, years)` | values, deltas, YoY / cumulative % (null on zero/missing base) |
| `calculate_effective_tax_rate(year)` | ratios with exact inputs |
| `reconcile_filing(year)` | expected-vs-reported checks, discrepancies |
| `search_filings(query, filters…)` | hybrid passage search |

Results carry no filing text (labels, headings, snippets, file names) unless
`RAG_TAX_MCP_FILING_TEXT=1`, since the connected agent may be cloud-hosted. Amounts are returned.

Every result: `status` (`ok|not_found|ambiguous|error`), `citations`, `notes`. Math is `Decimal` in
Python. Run: `uv run python -m src.mcp_servers.tax_rag_server` (wired in `.vscode/mcp.json`).
Tool calls are serialized by a lock because FastMCP uses worker threads and SQLite is single-connection.

**Net savings loss:** the form leaves the net box empty in a loss year. Asked by name,
`capital_gains_savings` is then gains total minus losses total: casilla `0422-0423` style, both boxes
cited and a note saying it was calculated. It abstains unless both totals exist and the result is negative.

`TaxTools` also has `take_home`, `versus` and `composition` for the dashboard export; they are not
registered as MCP tools.

**Loss declared apart:** some forms give the net loss in its own box, which is then used. **No
sales:** zero when there is no gains or losses box and the savings base is capital income alone, or
for years listed in `data/declared.yaml`.
