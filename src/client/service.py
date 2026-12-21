"""One answering path for the terminal and the web page: plan, run the tools, then word it."""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from src.client.planner import Plan, ToolCall, overall_status, plan, run_plan
from src.client.render import narrate, render_calls, render_sources
from src.config import Settings
from src.ingestion.pii_scrubber import format_receipt, strip_filing_text
from src.routing.llm_router import LLMRouter, PreparedRequest, RouterError

SYSTEM_PROMPT = (
    "You answer questions about Spanish IRPF (Modelo 100) filings using ONLY the VERIFIED FACTS "
    "provided. Never compute or estimate numbers yourself; quote them exactly as given. If a fact "
    "has status not_found or ambiguous, say so plainly and do not guess. Cite (year, casilla) for "
    "every number. This is not tax advice. Be concise. Answer in the language of the question, "
    "in plain text without Markdown."
)


@dataclass
class Draft:
    """Everything known before a model is asked. `prep` is None when Python wrote the answer."""
    plan: Plan
    calls: list[ToolCall]
    status: str
    facts_md: str
    sources_md: str
    summary: str
    router: LLMRouter | None
    prep: PreparedRequest | None

    @property
    def receipt(self) -> str | None:
        return format_receipt(self.prep.receipt) if self.prep and self.prep.receipt else None


@dataclass
class Reply:
    text: str | None  # None: no model answered, the facts stand on their own
    model: str
    warning: str | None = None


def llm_payload(calls) -> list[dict]:
    """Tool results for the prompt, without citation lists: they bloat it past a small model's
    context, and the sources are shown separately. Values keep their year and casilla."""
    return [{"tool": c.name, "args": c.args,
             "result": {k: v for k, v in c.result.items() if k != "citations"}} for c in calls]


def draft(question: str, tools, settings: Settings, mode: str, prior: Plan | None = None,
          force_llm: bool = False, completion_fn: Callable[..., Any] | None = None) -> Draft:
    p = plan(question, tools.adapter, tools.ledger.years(), prior)
    calls = run_plan(p, tools)
    status = overall_status(calls)
    facts_md = render_calls(calls)
    # multi-year figures are written in Python locally: the small model skips years
    summary = narrate(calls) if mode == "local" and not force_llm else ""
    router = prep = None
    if not summary:
        router = LLMRouter(mode, settings.load_models(), completion_fn)
        payload = llm_payload(calls)
        if mode == "public":
            payload = strip_filing_text(payload)
        user_msg = f"Question: {question}\n\nVERIFIED FACTS (status={status}):\n" + json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"))
        prep = router.prepare([{"role": "system", "content": SYSTEM_PROMPT},
                               {"role": "user", "content": user_msg}])
    return Draft(p, calls, status, facts_md, render_sources(calls), summary, router, prep)


def complete(d: Draft) -> Reply:
    if d.prep is None:
        return Reply(d.summary, "none")
    try:
        res = d.router.complete(d.prep)
    except RouterError as exc:
        return Reply(None, "none", str(exc))
    return Reply(res.text.strip(), res.model)
