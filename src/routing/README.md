# src/routing

`llm_router.py` — LiteLLM wrapper selected by `--mode local|public` (or `RAG_TAX_MODE`).

* `local` → alias `local-fast` (Ollama), no redaction, no external calls.
* The prompt carries tool results without citation lists (the CLI prints Sources itself).
  In public mode the CLI also drops text derived from the filing (snippets, labels, section
  headings, file names). For an
  alias with `num_ctx`, a prompt estimated not to fit raises `RouterError` instead of being truncated.
* `public` → alias `public-free` (Gemini): `prepare()` masks PII in every message and returns a
  Redaction Receipt (destination, payload size, masked counts, scope) that the CLI prints *before*
  sending. `complete()` raises `RouterError` on a missing key or failed call; the CLI then falls back
  to verified facts.

Aliases/models live in `config/models.yaml`. Tests inject `completion_fn`, so no network is needed.
