# Renta Radar

**Agentic RAG + a deterministic tax ledger** for Spanish IRPF filings, with MCP tools for AI agents.

Ask questions about your own Spanish income tax returns (IRPF, Modelo 100) and see how salary, capital
income, capital gains and the effective tax rate change over the years. It runs on your machine.

It reads the form's numbered boxes (*casillas*) from your PDFs into a local database. Every figure in
an answer is calculated in Python and cites the year, file, page and box it came from. A language model,
local (Ollama) or public (Gemini, with personal details masked), only words the result. Grafana shows
the figures over the years, with the same chat inside it, and a FastMCP server offers the tools to agents.

![At a glance, on made-up data](docs/screenshots/at-a-glance.png)

> Analytical / software-engineering reference project. **Not tax, legal or financial advice.**
> Aliases in `config/casilla_aliases.yaml` follow AEAT box descriptions (2012-2025); verify against your forms.
> The synthetic samples use the illustrative `config/casilla_aliases.demo.yaml`.

> [!WARNING]
> **Never upload a real tax filing to this repository**, in an issue, a pull request or a fork. That
> includes screenshots and amounts taken from one. See [Problems and contributions](#problems-and-contributions).

## Design in one paragraph

Numbers never come from an LLM. Ingestion parses casillas into SQLite (exact decimals + provenance:
year, file, page, raw label, confidence). MCP tools (`get_casilla`, `find_casillas`, `compare_casillas`, `summarize_casillas`,
`calculate_effective_tax_rate`, `reconcile_filing`, plus `search_filings`) do all arithmetic in Python.
Absent data returns `not_found`, ambiguous aliases return `ambiguous` — never a guess. Passages are
PII-scrubbed, embedded on CPU (FastEmbed), stored in Qdrant, and searched hybrid (dense + BM25, RRF).

```
PDF/txt → pdf_extractor → adapter(casilla_parser) ─┬→ SQLite ledger (values + provenance)
                                 └→ pii_scrubber → chunks → Qdrant + SQLite
question → planner → MCP tool functions → verified facts → [LLM router] → answer + Sources
```

## Supported systems

| System | Status |
|---|---|
| Linux, x86-64 | Supported (developed on Ubuntu) |
| Windows 10/11 through WSL 2 | Supported: run everything inside the Linux distribution |
| Native Windows (PowerShell, cmd) | Not supported: needs bash |
| macOS, ARM | Not tested |

It needs Docker with Compose, and about 4 GB of disk. The optional local model needs about 10 GB more
and up to 7 GB of memory.

## Docker only

The shortest way in: Docker with Compose, bash and git. No uv or Python needed.

```bash
git clone https://github.com/jlgaga/renta-radar.git && cd renta-radar
./renta-radar.sh up                  # builds the app image, starts Qdrant, Grafana and the chat
./renta-radar.sh demo                # synthetic data, with citations
./renta-radar.sh charts --demo       # dashboards on the demo data: http://127.0.0.1:3000
# your own filings: put PDFs in data/raw_pdfs/, then
./renta-radar.sh ingest && ./renta-radar.sh charts            # --lang es for Spanish
./renta-radar.sh ask 'What was my salary in 2022?'
./renta-radar.sh down
```

`./renta-radar.sh up local` and `./renta-radar.sh pull-model` add the local model. `./renta-radar.sh help` lists the commands.

## Quick Start

With `uv` and `make`, for working on the code too.

```bash
# 0. Prereqs: Docker with Compose, git, make, curl, uv
sudo apt install -y git make curl                     # Ubuntu / Debian, if missing
curl -LsSf https://astral.sh/uv/install.sh | sh       # then restart the shell

# 1. Clone
git clone https://github.com/jlgaga/renta-radar.git && cd renta-radar

# 2. Configure and install
cp .env.example .env            # optional for local/demo; GEMINI_API_KEY only for --mode public
uv sync

# 3. Verify, start the containers, run the zero-risk demo on synthetic data
make doctor
make up
make demo                        # answers in the terminal
make charts DEMO=1               # fills the dashboards: http://127.0.0.1:3000

# 4. Your own filings: put PDFs in data/raw_pdfs/ (gitignored), then
make ingest                      # DRY_RUN=1 to preview; unchanged files are skipped
make charts                      # dashboards on your figures; run again after each ingest
make up-local && make pull-model # optional local model (about 10 GB); without it you get the facts and a warning
make ask Q='What was my salary in 2022?'
make ask Q='Compare interest from 2021 to 2023' MODE=public    # prints a Redaction Receipt
make chat
```

## Dashboards

Grafana dashboards as code: Python computes the figures with the same tools the CLI uses, writes a small
chart database, and Grafana only draws it. Until `make charts` has written it, the panels are empty and say
`unable to open database file`. Try it on the made-up data:

```bash
make up                # Qdrant + Grafana + chat
make charts DEMO=1     # then open http://127.0.0.1:3000  (no login)
```

**Money kept** is what was left of your income. No box on the form holds it, so it is calculated:

| | Calculation |
|---|---|
| Salary | gross salary − social security − tax withheld from salary |
| Capital income | capital income − tax withheld on it |
| Capital gains | gains − tax withheld on them |
| Total | all income − social security − the year's actual tax |

The three sources subtract the tax **withheld** during the year. The total subtracts the tax **finally
due**, so the sources do not add up to it: the gap is mostly what you paid or got back with the return.
For example, with made-up figures: salary 30,000, social security 1,900 and 5,000 withheld leave 23,100;
capital income 1,000 with 190 withheld leaves 810. Together that is 23,910. If the year's tax is 5,600,
410 more than was withheld, the total is 31,000 − 1,900 − 5,600 = 23,500. If a box needed for a
figure is missing, the figure is left blank rather than counted as zero.

**Years without sales.** An empty capital gains box could mean "no sales" or "not read", so it counts
as zero only when:

* the form itself shows it: no gains or losses box is filled in, and the savings tax base equals the
  capital income, so no gain went into it (marked as worked out from the form); or
* you say so, when the form cannot show it: `no_sales: [2021]` in `data/declared.yaml`, which is
  gitignored (marked as declared by you).

![Details](docs/screenshots/details.png)

![Operations](docs/screenshots/operations.png)

Four pages, generated by `src/viz/dashboards.py` (a test fails if the committed JSON differs):

* **At a glance** (home): the year you pick against any other, every figure side by side, then the
  trends, shares and heatmaps over all years.
* **Details**: one topic at a time, a chart per figure with its boxes and pages; then which years have
  each figure and every box of one year.
* **Operations**: how the tool itself is doing.
* **Ask**: the chat, below.

* `make charts LANG=es` loads the dashboards in Spanish, using Modelo 100 wording; `make charts` goes
  back to English. Each figure has a tooltip saying what it means, with its box number.
* On your own filings run `make charts`. The dashboards then show **real amounts**: they are served on
  `127.0.0.1` only, with no login, so anyone using this machine can read them.
* Grafana never mounts the ledger, only `outputs/charts/`. The first start downloads the SQLite plugin.

## Ask: the chat inside Grafana

![Ask](docs/screenshots/ask.png)

The **Ask** page (in the *Dashboards* menu; *Preguntar* in Spanish) is `make chat` in the browser:
same planner, tools and citations. `make up` and `make charts` start it, and it reads the same data
as the dashboards (the demo after `make charts DEMO=1`, otherwise your ledger).

* **Use local model** is ticked when the page opens and nothing leaves the machine. It needs
  `make up-local` and, once, `make pull-model`; without them you get the verified facts and a warning.
* Untick it for the public model. It needs `GEMINI_API_KEY` in `.env`, shows the Redaction Receipt
  first, and sends the question and the figures, **amounts included**.
* It is served on `127.0.0.1:8000` with no login, and only answers its own page. Anyone using this
  machine can ask it about your figures.
* Grafana runs no model and never reads the ledger: it only frames the page. For that it allows raw
  HTML in text panels, which only the dashboards in this repo can use.

## Commands

| Command | What it does |
|---|---|
| `make up` / `make down` | Start (and wait for Qdrant) / stop Qdrant, Grafana and the chat. `down` also stops Ollama. |
| `make charts [DEMO=1]` | Export the figures and (re)start Grafana and the chat. |
| `make check-dashboards` | After `make charts DEMO=1`: run every panel query. |
| `make up-local` | Qdrant + Ollama (`local-llm` profile) for offline inference. |
| `make pull-model` | Download the local model once, after `make up-local`. |
| `make doctor` | Deps, config, SQLite schema version, `.env`, LLM mode, Docker, Qdrant. Qdrant down = warning (lexical-only search). |
| `make demo` | Ingest `examples/sample_data/` into `data/demo/`, run 4 smoke queries with citations. `EMBEDDINGS=fastembed` for real embeddings (downloads a model on first use; default `hash` is offline). |
| `make ingest` | Ingest `data/raw_pdfs/` (`DRY_RUN=1` to preview). |
| `make verify-rebuild` | Ingest the source files again into a throwaway ledger and compare boxes and chart data with yours. Exit 1 if they differ; values are never printed. |
| `make inspect` | For rejected filings: page counts, header checks and masked line shapes (no words or amounts). |
| `make ask Q='…' [MODE=public\|local]` | Single question. Add `--no-llm` via `uv run python -m src.client.cli ask … --no-llm` to show facts only. |
| `make chat` | Interactive; follow-ups reuse prior years/casillas. |
| `make eval` | Golden queries (`tests/eval_queries.json`) incl. abstention cases, on synthetic data. |
| `make clean` | Delete `data/demo`, `data/eval_tmp`, `outputs/`, caches. **Never** touches `data/raw_pdfs/` or `data/ledger.db`. |
| `make test` / `make lint` | `uv run pytest` / `uv run ruff check .` |

## Modes and privacy

* In local mode, multi-year answers (comparisons, totals, averages) are worded in Python from the
  tool results, with no model call. `--llm` (`make ask ... LLM=1`) asks the model instead.
* `--mode local` (default; `RAG_TAX_MODE`): Ollama via LiteLLM. No filing data leaves the machine and no API is
  called; the first run downloads the models and container images.
* `--mode public`: Gemini free tier. Every outbound message is scrubbed (NIF/NIE, IBAN, account
  numbers, email, phone, addresses, names) and a **Redaction Receipt** is printed first. Only the
  question and verified ledger facts are sent — never files, file names, or labels and headings read
  from them. **Amounts are sent**: that is what the model answers about. Masking is pattern-based
  and only finds names after a label, so keep names out of questions, and check the provider's data-use
  terms for your tier: a free tier may let the provider use what you send to improve its products.
* If the LLM is unreachable or keyless, the CLI prints the verified facts and citations instead.
* Git-ignored: `data/`, `outputs/`, `*.pdf`, `*.db`, `*.sqlite*`, `.env`. Fixtures are fictional.
* The CLI calls the same tool functions in-process; `uv run python -m src.mcp_servers.tax_rag_server`
  serves them over stdio; `.vscode/mcp.json` sets this up for VS Code agents such as Copilot.
  A cloud-hosted agent that connects receives the **amounts** it asks for. Labels, headings, text
  excerpts and file names are withheld unless `RAG_TAX_MCP_FILING_TEXT=1` (local agents only).

## Layout

`src/adapters` (protocol + `modelo_100_es`) · `src/ingestion` · `src/storage` · `src/mcp_servers` ·
`src/routing` · `src/client` · `src/viz` · `config/` · `docker/` · `examples/sample_data/` · `tests/`.
Several folders have their own short README. See [ARCHITECTURE.md](ARCHITECTURE.md). Commands, packages and containers keep the
working name `rag_tax`.

## Problems and contributions

This is a personal project with no promised support. Issues with bugs and ideas are welcome. Pull
requests may not be merged, so open an issue before writing code.

Issues are public. For a filing that is rejected or misread, post the output of `make inspect` (or
`./renta-radar.sh inspect`), which replaces words and amounts with placeholders. Read it before
posting, and never attach the file itself. Use the synthetic samples in `examples/sample_data/` to
reproduce anything else.

## License

[MIT](LICENSE).
