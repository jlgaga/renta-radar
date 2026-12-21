# docker

`docker-compose.yml`: `qdrant`, `grafana` and `chat` (default stack) and `ollama` (profile
`local-llm`). Ports are published on `127.0.0.1` only. Ingestion, the CLI and the MCP server run on
the host via `uv run`.

```bash
make up         # qdrant, grafana and chat; waits for qdrant
make up-local   # + ollama
make pull-model # once: downloads the model in config/models.yaml
make down
```
Volumes live under the gitignored `data/`.

**Without uv or Python:** `../renta-radar.sh` runs everything in containers. `app` (profile `tools`) is the same
image as `chat`, run once per command: `./renta-radar.sh ingest` is `docker compose run --rm app ingest`.

**Grafana** (default stack, `make up`): http://127.0.0.1:3000, no login, view only. It mounts
`outputs/charts/` (the chart export) and `docker/grafana/`, never the ledger. The first start downloads
the SQLite plugin, so it needs internet once.

**Chat** (`app/Dockerfile`, http://127.0.0.1:8000): the Ask page Grafana frames. The image holds
code and locked dependencies only; `data/` and `config/` are mounted and `GEMINI_API_KEY` is passed
at run time. `make charts` and `make up` rebuild it when the code changes.
