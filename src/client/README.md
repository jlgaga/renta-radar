# src/client

* `cli.py` — `doctor | ingest | inspect | demo | ask | chat | eval | charts | verify-rebuild`
  (`uv run python -m src.client.cli …`).
* `service.py` — one answering path (plan, tools, wording) for the terminal and the web page.
* `web.py` + `static/` — the Ask page: `GET /`, `POST /api/ask` (receipt, then answer), local model
  by default, answers only its own page.
* `planner.py` — deterministic question → tool calls (years, ranges, aliases, casilla codes; intents
  get / compare / rate / reconcile / search). The LLM only phrases the answer; it never chooses numbers.
* `render.py` — Markdown tables, `Sources:` list (year · file · page · casilla), CSV export to `outputs/`.

Flags: `--mode local|public`, `--no-llm` (facts only; in public mode shows a receipt preview),
`--demo` (use `data/demo`), `--csv NAME`. Each run logs mode/model/latency_ms/tool_calls to SQLite.

`charts` writes `outputs/charts/metrics.db` for the Grafana dashboards (`make charts`, or `DEMO=1`
for synthetic data only).
