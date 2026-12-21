# Renta Radar: architecture

Agentic RAG plus a deterministic ledger for Spanish IRPF (Modelo 100) filings. Not tax advice.

The LLM does not choose tools or do arithmetic. A rule-based planner picks the tools, the tools
compute with `Decimal` and attach citations, and the LLM only receives the resulting facts.

Two front ends share that path: the terminal (`ask`, `chat`) and the **Ask** page inside Grafana. The
dashboards draw an export of figures computed by the same tools.

## Infrastructure

```mermaid
flowchart LR
    browser(["Browser"])
    host["Host: make, uv run<br/>ingest, charts, CLI, MCP"]

    subgraph compose["docker/docker-compose.yml, ports on 127.0.0.1 only"]
        grafana["grafana :3000<br/>draws, no login"]
        chat["chat :8000<br/>src/client/web.py"]
        qdrant["qdrant :6333"]
        ollama["ollama :11434<br/>profile local-llm"]
    end

    data[("data/<br/>ledger, raw files,<br/>model cache")]
    export[("outputs/charts/<br/>metrics.db")]
    gemini["Gemini API"]

    browser --> grafana
    browser -->|"framed in the Ask page"| chat
    host --> data
    host --> export
    export -->|"read-only"| grafana
    data <-->|"read and run log"| chat
    chat --> qdrant
    chat -->|"local model"| ollama
    chat -->|"public model, masked"| gemini
    host --> qdrant
```

| Service | Image | Mounts | Memory cap |
|---|---|---|---|
| `grafana` | `grafana/grafana`, pinned | `outputs/charts/` and `docker/grafana/`, read-only | 512 MB |
| `chat` | built from `docker/app/Dockerfile` | `data/`, `config/` (read-only) | 2 GB |
| `qdrant` | `qdrant/qdrant` | `data/qdrant_storage` | 1.5 GB |
| `ollama` (profile `local-llm`) | `ollama/ollama` | `data/ollama_models` | 7 GB |

## Components

Solid arrows show data flow. Dotted arrows mean "uses" and point from the user to what it uses.

```mermaid
flowchart TD
    user(["User"])
    files[/"Filings: PDF or TXT"/]

    subgraph client["Client: src/client"]
        cli["cli.py<br/>commands"]
        web["web.py<br/>the Ask page"]
        service["service.py<br/>answer pipeline"]
        planner["planner.py<br/>rule-based tool selection"]
        render["render.py<br/>facts, sources, CSV"]
    end

    subgraph ingestion["Ingestion: src/ingestion"]
        indexer["indexer.py<br/>ingest pipeline and chunking"]
        verify["verify.py<br/>rebuild and compare"]
        extractor["pdf_extractor.py<br/>page text, positions, file hash"]
        parsers["casilla_parser.py<br/>positional_parser.py"]
        scrubber["pii_scrubber.py<br/>masking and Redaction Receipt"]
        embedder["embedder.py<br/>FastEmbed or hash"]
    end

    subgraph adapters["Adapter: src/adapters"]
        adapter["modelo_100_es<br/>header detection, aliases,<br/>rate and reconcile rules"]
    end

    subgraph mcp["FastMCP server: src/mcp_servers"]
        tools["TaxTools in tax_rag_server.py<br/>get_casilla, find_casillas,<br/>compare_casillas, summarize_casillas,<br/>calculate_effective_tax_rate,<br/>reconcile_filing, search_filings"]
    end

    subgraph storage["Storage: src/storage"]
        ledger["sqlite_db.py<br/>Ledger"]
        retrieval["retrieval.py<br/>BM25 and dense, fused with RRF"]
        qstore["qdrant_store.py<br/>QdrantStore"]
        sqlite[("SQLite<br/>filings, casilla_values,<br/>chunks, run_telemetry")]
        qdrant[("Qdrant<br/>vectors and metadata")]
    end

    subgraph routing["LLM routing: src/routing"]
        router["llm_router.py<br/>LLMRouter via LiteLLM"]
    end

    ollama["Ollama<br/>local mode"]
    gemini["Gemini API<br/>public mode"]
    mcpclient(["External MCP client"])

    %% ingest path
    files -->|"read"| extractor
    extractor -->|"pages and positions"| indexer
    indexer -->|"pages"| adapter
    adapter -->|"year and casilla records"| indexer
    indexer -->|"page text"| scrubber
    scrubber -->|"masked chunks"| indexer
    indexer -->|"records and chunks"| ledger
    ledger <-->|"read and write"| sqlite
    ledger -->|"chunks not yet indexed"| indexer
    indexer -->|"chunk text"| embedder
    indexer -->|"chunks and vectors"| qstore
    qstore <-->|"upsert and search"| qdrant

    %% question path
    user -->|"command or question"| cli
    user -->|"question in Grafana"| web
    cli --> service
    web --> service
    service -->|"question"| planner
    planner -->|"tool calls"| tools
    mcpclient <-->|"MCP over stdio"| tools
    ledger -->|"facts and years"| tools
    ledger -->|"candidate chunks"| retrieval
    qstore -->|"dense hits"| retrieval
    retrieval -->|"ranked snippets"| tools
    tools -->|"status, values, citations"| render
    render -->|"formatted facts and sources"| service
    service -->|"question and verified facts"| router
    router -->|"prompt, unredacted"| ollama
    router -->|"prompt, redacted"| gemini
    ollama -->|"answer text"| router
    gemini -->|"answer text"| router
    router -->|"answer"| service
    cli -->|"answer, sources, receipt"| user
    web -->|"receipt, then answer"| user
    cli -->|"run telemetry"| ledger
    web -->|"run telemetry"| ledger

    %% code dependencies
    cli -.-> indexer
    cli -.-> verify
    verify -.-> indexer
    parsers -.-> scrubber
    adapter -.-> parsers
    planner -.-> adapter
    tools -.->|"aliases and rules"| adapter
    tools -.->|"search_filings"| retrieval
    retrieval -.->|"query vector"| embedder
    router -.-> scrubber
```

The diagram omits `src/config.py` (settings, used by the CLI, the chat and the server), `diagnose.py`
(`inspect` command) and `adapters/base.py` (shared types and the adapter protocol).

## Subsystems

| Subsystem | Responsibility | Depends on |
|---|---|---|
| Client (`src/client`) | CLI commands, the Ask web page, deterministic planning, answer assembly, output | MCP tools, routing, ingestion, storage, adapter, config |
| Ingestion (`src/ingestion`) | Extract, parse, mask, chunk, embed; verify that a rebuild matches | Adapter, storage |
| Adapter (`src/adapters`) | Everything specific to Modelo 100: header, boxes, year-aware aliases, rules | Ingestion parsers |
| Storage (`src/storage`) | SQLite ledger (source of truth for values), Qdrant vectors, hybrid retrieval | Adapter types (`CasillaRecord`) |
| FastMCP server (`src/mcp_servers`) | The seven tools and all tax arithmetic, including the figures only the dashboards use (money kept, one year against another, shares) | Adapter, storage, embedder, config |
| LLM routing (`src/routing`) | Local or public model switch, redaction before public calls | PII scrubber |
| Dashboards (`src/viz`) | Export the figures, generate the Grafana pages in English and Spanish | MCP tools, config |

The adapter and ingestion packages depend on each other: the indexer works through the adapter
protocol, and the Modelo 100 adapter calls the ingestion parsers.

## Data flows

### Ingest (`ingest`, `demo`)

1. Each file is hashed. A file whose hash is already in the ledger is skipped (`--relabel` only
   fills in missing box names).
2. Page text is extracted. The adapter detects the tax year and parses casillas, using text
   positions for the years that need them.
3. Repeated casillas with different values, and amounts that cannot be assigned to one box, are
   omitted and reported.
4. Page text is split into chunks, which are PII-masked before they are stored, as are section
   headings and identifiers in file names. Ingest also re-masks headings stored by older versions.
5. SQLite receives the filing, its casilla values and its chunks. Chunks are then embedded and
   upserted to Qdrant. If Qdrant is unreachable, indexing is deferred to a later ingest run.

`--dry-run` stops after parsing and stores no filings.

### Question (`ask`, `chat`, the Ask page)

1. The planner picks an intent (get, compare, summary, find, rate, reconcile or search) and calls `TaxTools`.
2. Value tools read exact facts from the ledger. `search_filings` combines BM25 over SQLite chunks
   with Qdrant dense search; without Qdrant it is lexical only.
3. Each result has a status (`ok`, `not_found`, `ambiguous` or `error`) and citations.
4. The router sends the question and results to the model. In public mode, `snippet` and
   `raw_label` fields are removed, the messages are scrubbed and a Redaction Receipt is printed
   before the call.
5. If the call fails, or with `--no-llm`, the verified facts are shown on their own. Each run is
   logged to `run_telemetry`.

Reconcile rules are chosen per alias catalogue (`reconcile:` in the YAML): real filings check state
and regional net against gross tax and the final result; the two base-composition rules hold only for
the synthetic model.

`demo` and `eval` run the planner and tools without calling an LLM.

### The Ask page

Grafana frames `src/client/web.py`; it runs no model and never reads the ledger. The page's **Use
local model** box is ticked by default. In public mode the receipt is sent to the page before the
model is called. The service answers only its own page: it checks the `Host`, the `Origin` and the
content type, allows framing only by the local Grafana and handles one question at a time. It reads
the same ledger as the dashboards on screen (demo or real).

### Figures the form does not state directly

* **Net loss:** when the net gains box is empty in a loss year, the loss comes from the box that
  declares it, or from gains total minus losses total.
* **No sales:** zero when the year has no gains or losses box and the savings base is the capital
  income alone, marked as worked out from the form. `data/declared.yaml` (`no_sales`) covers years
  the form cannot show, marked as declared by the user.
* **Money kept:** income less what was withheld, per source; the total is less social security and
  the year's actual tax.

### Rebuild check (`make verify-rebuild`)

The source files are ingested into a temporary ledger beside the real one, which is compared box by
box and through the chart export, then removed. It prints years, box numbers and table names only.

## Runtime

| Component | Where it runs | Notes |
|---|---|---|
| CLI, ingest, chart export | Host, via `uv run` | The CLI calls `TaxTools` in-process, not over MCP |
| Ask page | Docker, `make up` or `make charts` | The same code as the CLI, in a container |
| Grafana | Docker, `make up` or `make charts` | Four pages; view only |
| MCP server | Host: `uv run python -m src.mcp_servers.tax_rag_server` | stdio, for external MCP clients |
| Qdrant | Docker, `make up` | Optional: search degrades to lexical |
| Ollama | Docker, `make up-local` | Needed for local-mode answers |
| Embedding model | `data/model_cache` | Downloaded on first use |
| Gemini | External API | Public mode only; needs `GEMINI_API_KEY` |

Models are set in `config/models.yaml`, paths and retrieval settings in `config/app.yaml`. The
`demo` profile uses its own database, alias file and Qdrant collection.

## Dashboards

```mermaid
flowchart LR
  L[(SQLite ledger)] --> T[TaxTools: Decimal math]
  T --> E[src/viz/export.py]
  R[run telemetry] --> E
  E --> M[(outputs/charts/metrics.db)]
  M -->|read-only mount| G[Grafana on 127.0.0.1]
  P[src/viz/dashboards.py] --> J[dashboard JSON] --> G
```

| Page (Spanish) | Shows |
|---|---|
| At a glance (De un vistazo), home | The chosen year against any other, then the trends over all years |
| Details (Detalle) | One topic figure by figure with its boxes; coverage and every box |
| Operations (Funcionamiento) | Questions, response times, models, data health |
| Ask (Preguntar) | The chat |

Grafana sees only the export, which holds figures, boxes, pages and official box names, never filing
text or file names. Dashboard queries select rows; they do no tax math. The pages are code: a test compares them with the
committed JSON, and a page removed from the code is removed from Grafana.
