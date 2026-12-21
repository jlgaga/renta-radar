# All Python targets go through `uv run`. No system pip / global python.
SHELL := /bin/bash
# .env only fills in ${...} in the compose file; each container gets just what the file names
COMPOSE := docker compose $(if $(wildcard .env),--env-file .env,) -f docker/docker-compose.yml
# LANG is also the system locale, so only one typed on the command line counts; `up` keeps the last choice
CHARTS_LANG := $(if $(filter command line,$(origin LANG)),$(LANG),$(or $(shell cat outputs/charts/lang 2>/dev/null),en))
charts: CHARTS_LANG := $(if $(filter command line,$(origin LANG)),$(LANG),en)
export CHARTS_SUFFIX = $(if $(filter es,$(CHARTS_LANG)),-es,)
# the chat reads the same data as the dashboards: demo or real, as last charted
CHARTS_PROFILE := $(or $(shell cat outputs/charts/profile 2>/dev/null),default)
charts: CHARTS_PROFILE := $(if $(DEMO),demo,default)
export CHAT_PROFILE = $(CHARTS_PROFILE)
export CHAT_LANG = $(CHARTS_LANG)
export CHAT_UID := $(shell id -u)
export CHAT_GID := $(shell id -g)
CLI := uv run python -m src.client.cli
MODE ?=
DEMO ?=
Q ?=
DRY_RUN ?=
EMBEDDINGS ?= hash
# keep in sync with config/models.yaml
OLLAMA_MODEL ?= qwen2.5:3b

.PHONY: up down up-local pull-model doctor demo ingest inspect ask chat eval charts check-dashboards verify-rebuild clean test lint

up:  ## Start Qdrant, Grafana and the chat (default stack) and wait until Qdrant is healthy
	mkdir -p outputs/charts data/raw_pdfs
	$(COMPOSE) up -d --build qdrant grafana chat
	$(CLI) doctor --wait-qdrant 30 --quiet

down:  ## Stop all containers (data/ volumes are kept)
	$(COMPOSE) --profile local-llm down

up-local:  ## Start the default stack + Ollama (local-llm profile)
	mkdir -p outputs/charts data/raw_pdfs
	$(COMPOSE) --profile local-llm up -d --build
	$(CLI) doctor --wait-qdrant 30 --quiet

pull-model:  ## Download the local LLM into the running Ollama container (~2 GB, once)
	$(COMPOSE) --profile local-llm exec ollama ollama pull $(OLLAMA_MODEL)

doctor:  ## Preflight: deps, config, SQLite schema, Qdrant, model config
	$(CLI) doctor

demo:  ## Ingest synthetic samples and run smoke queries with citations (offline-safe)
	RAG_TAX_EMBEDDINGS=$(EMBEDDINGS) $(CLI) demo

ingest:  ## Ingest data/raw_pdfs/ (DRY_RUN=1 preview; unchanged skipped; RELABEL=1 adds missing box names)
	$(CLI) ingest $(if $(DRY_RUN),--dry-run,) $(if $(RELABEL),--relabel,)

inspect:  ## Masked layout diagnostics for data/raw_pdfs (no names or amounts)
	$(CLI) inspect

ask:  ## Single-shot query: make ask Q='...' [MODE=public|local] [LLM=1]
	@test -n "$(Q)" || { echo "usage: make ask Q='question' [MODE=public|local]"; exit 2; }
	$(CLI) ask "$(Q)" $(if $(MODE),--mode $(MODE),) $(if $(LLM),--llm,)

chat:  ## Interactive chat [MODE=public|local]
	$(CLI) chat $(if $(MODE),--mode $(MODE),)

charts:  ## Export figures and (re)start Grafana: make charts [DEMO=1 for synthetic data] [LANG=es]
	$(CLI) charts $(if $(DEMO),--demo,) --lang $(CHARTS_LANG)
	echo $(CHARTS_LANG) > outputs/charts/lang
	echo $(CHARTS_PROFILE) > outputs/charts/profile
	$(COMPOSE) up -d --build grafana chat
	$(COMPOSE) restart grafana chat
	@echo "dashboards: http://127.0.0.1:3000"

check-dashboards:  ## After make charts DEMO=1: run every panel query against Grafana
	uv run python scripts/check_dashboards.py

verify-rebuild:  ## Re-ingest data/raw_pdfs into a throwaway ledger and compare it with yours
	$(CLI) verify-rebuild

eval:  ## Golden queries in tests/eval_queries.json against synthetic data
	$(CLI) eval

test:
	uv run pytest

lint:
	uv run ruff check .

clean:  ## Reset demo/test/cache artifacts. NEVER touches data/raw_pdfs/ or data/ledger.db
	rm -rf data/demo data/eval_tmp outputs .pytest_cache .ruff_cache
	mkdir -p outputs/charts
	find . -type d -name __pycache__ -not -path "./.venv/*" -not -path "./data/raw_pdfs/*" -prune -exec rm -rf {} +
	@echo "clean: demo/test/cache artifacts removed (data/raw_pdfs preserved)"
