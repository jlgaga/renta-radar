# One image for the chat page and the commands (ingest, charts, ask, ...). Code and locked
# dependencies only: filings, ledger and settings are mounted when it runs, and the API key arrives
# as an environment variable.
FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache

FROM python:3.12-slim-bookworm
WORKDIR /app
COPY --from=build /app/.venv ./.venv
COPY src ./src
ENTRYPOINT ["/app/.venv/bin/python", "-m"]
CMD ["src.client.web"]
