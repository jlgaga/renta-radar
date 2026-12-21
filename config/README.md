# config

* `app.yaml` — paths, default mode, Qdrant, embeddings, retrieval, ingestion. Env overrides:
  `RAG_TAX_MODE`, `RAG_TAX_DB_PATH`, `RAG_TAX_ALIASES_PATH`, `QDRANT_URL`, `RAG_TAX_EMBEDDINGS`.
* `casilla_aliases.yaml` — year-aware aliases (`from`/`to`) for real filings, 2012-2025, taken from
  AEAT record layouts and box dictionaries. An alias mapping to >1 casilla in a year returns `ambiguous`.
  An optional `note` (sign, scope) is shown with every value found through that alias.
* `casilla_labels/<year>.tsv` — official AEAT name of every box, built by
  `scripts/build_casilla_labels.py` from files listed at
  https://sede.agenciatributaria.gob.es/Sede/ayuda/disenos-registro/ejercicios-anteriores-modelos-100-199.html
  (2012-2024) and .../modelos-100-199.html (2025). Rebuild rather than edit by hand.
* `casilla_aliases.demo.yaml` — illustrative catalogue for the synthetic samples, tests and eval.
  Override the real one with `RAG_TAX_ALIASES_PATH`.
* `models.yaml` — LiteLLM aliases for `public-free` and `local-fast`. Model names change; verify.

`charts.yaml` lists the figures, order and colours of the Grafana dashboards. Add a new alias to one
topic there; a test fails otherwise. `charts_text.yaml` holds each figure's meaning and the Spanish
wording.
