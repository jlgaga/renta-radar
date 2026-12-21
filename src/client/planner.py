"""Deterministic question -> tool-call planner. The LLM never does the math or picks the numbers."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from src.adapters.modelo_100_es.adapter import norm

_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_RANGE = re.compile(r"\b((?:19|20)\d{2})\s*(?:-|–|to|a|and|y|through)\s*((?:19|20)\d{2})\b", re.I)
_CODE = re.compile(r"\b\d{4}\b")
# 3-digit boxes (older forms) only count when introduced as such: a bare "100" is usually not a casilla
_SHORT_CODE = re.compile(r"\b(?:casillas?|box(?:es)?)\s+(\d{3})\b", re.I)
_RATE = ("effective", "tipo efectivo", "tasa efectiva", "tax rate", "withholding rate")
_SINCE = re.compile(r"\b(?:since|desde)\s+(20\d{2})\b|\bfrom\s+(20\d{2})\s+onwards?\b")
_NUMBERS = {w: n for n, words in enumerate(
    ("two dos", "three tres", "four cuatro", "five cinco", "six seis", "seven siete", "eight ocho",
     "nine nueve", "ten diez"), start=2) for w in words.split()}
_LAST_N = re.compile(rf"\b(?:last|past|ultimos)\s+(\d{{1,2}}|{'|'.join(_NUMBERS)})\s+(?:years|anos)\b")
_MARGINAL = re.compile(r"\bmarginal\b.*\brate\b|\btipo marginal\b")
# looked for only outside box names: "minimo del contribuyente" and "tipo medio" are boxes, not sums
_AGGREGATE = re.compile(
    r"\b(?:average|mean|promedio|media|medio|highest|lowest|maximum|minimum|max|min|maximo|minimo|"
    r"mayor|menor|most|least|totals?|sum|suma|acumulado)\b")
# phrases that contain an alias term but mean something no alias covers
_UNSUPPORTED = ("intereses de demora", "late payment interest", "late interest", "default interest")
_RECON = ("reconcil", "cuadra", "discrepan", "consisten", "sanity check", "verify the filing")


@dataclass
class Plan:
    intent: str  # get | compare | summary | find | rate | reconcile | search | unsupported
    years: list[int] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)
    text: str = ""


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]
    result: dict[str, Any]


def _years(q: str) -> list[int]:
    ys: set[int] = set()
    for a, b in _RANGE.findall(q):
        lo, hi = sorted((int(a), int(b)))
        if hi - lo <= 15:
            ys.update(range(lo, hi + 1))
    ys.update(int(y) for y in _YEAR.findall(q))
    return sorted(ys)


def _relative_years(q: str, explicit: list[int], ledger_years: list[int]) -> list[int]:
    """Resolve 'since 2020' and 'last 3 years' against the filings on hand (`q` is normalised)."""
    if len(explicit) == 1 and ledger_years and (m := _SINCE.search(q)):
        return list(range(int(m.group(1) or m.group(2)), ledger_years[-1] + 1)) or explicit
    if not explicit and (m := _LAST_N.search(q)):
        n = _NUMBERS.get(m.group(1)) or int(m.group(1))
        return ledger_years[-n:] if n else []
    return explicit


def _without_terms(q: str, terms: dict[str, set[str]]) -> str:
    for term in sorted(terms, key=len, reverse=True):
        q = re.sub(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", " ", q)
    return q


def _queries(question: str, terms: dict[str, set[str]]) -> list[str]:
    found: list[str] = [c for c in _CODE.findall(question) if not _YEAR.fullmatch(c)]
    found += _SHORT_CODE.findall(question)
    text = norm(question)
    for phrase in _UNSUPPORTED:
        if phrase in text:
            text = text.replace(phrase, " ")
            found.append(phrase)  # no alias by this name, so the lookup reports not_found
    for term in sorted(terms, key=len, reverse=True):
        pat = rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])"
        if re.search(pat, text):
            text = re.sub(pat, " ", text)  # consume so 'cuota liquida' doesn't also match 'cuota'
            keys = terms[term]
            found.append(next(iter(keys)) if len(keys) == 1 else term)  # ambiguous term stays as-is
    return list(dict.fromkeys(found))


def plan(question: str, adapter, ledger_years: list[int], prior: Plan | None = None) -> Plan:
    q = norm(question)
    ys = (_relative_years(q, _years(question), ledger_years)
          or (prior.years if prior else []) or ledger_years)
    if _MARGINAL.search(q):
        return Plan("unsupported", ys, text=question)
    queries = list(dict.fromkeys(
        a for found in _queries(question, adapter.alias_terms()) for a in adapter.expand(found)))
    # an average rate is a box on the form; other rates are computed
    if any(k in q for k in _RATE) and not any(a.startswith("average_rate") for a in queries):
        return Plan("rate", ys, text=question)
    if any(k in q for k in _RECON):
        return Plan("reconcile", ys, text=question)
    if not queries and prior and prior.intent in ("get", "compare", "summary"):
        queries = prior.queries
    if queries and len(ys) > 1 and _AGGREGATE.search(_without_terms(q, adapter.alias_terms())):
        return Plan("summary", ys, queries, question)
    if queries:
        return Plan("compare" if len(ys) > 1 else "get", ys, queries, question)
    if any(adapter.search_names(question, y) for y in ys):
        return Plan("find", ys, text=question)
    return Plan("search", _years(question), text=question)


def run_plan(p: Plan, tools) -> list[ToolCall]:
    calls: list[ToolCall] = []
    if p.intent == "get":
        for y in p.years:
            for c in p.queries:
                calls.append(ToolCall("get_casilla", {"year": y, "casilla_or_alias": c},
                                      tools.get_casilla(y, c)))
    elif p.intent == "compare":
        calls.append(ToolCall("compare_casillas", {"casillas_or_aliases": p.queries, "years": p.years},
                              tools.compare_casillas(p.queries, p.years)))
    elif p.intent == "summary":
        calls.append(ToolCall("summarize_casillas", {"casillas_or_aliases": p.queries, "years": p.years},
                              tools.summarize_casillas(p.queries, p.years)))
    elif p.intent == "find":
        calls += [ToolCall("find_casillas", {"query": p.text, "year": y}, tools.find_casillas(p.text, y))
                  for y in p.years]
    elif p.intent == "rate":
        calls += [ToolCall("calculate_effective_tax_rate", {"year": y}, tools.calculate_effective_tax_rate(y))
                  for y in p.years]
    elif p.intent == "reconcile":
        calls += [ToolCall("reconcile_filing", {"year": y}, tools.reconcile_filing(y)) for y in p.years]
    elif p.intent == "unsupported":
        calls.append(ToolCall("none", {}, {"status": "not_found", "citations": [], "notes": [
            "marginal tax rates are not computed; only effective and withholding rates are"]}))
    else:
        kw: dict[str, Any] = {"year": p.years[0]} if len(p.years) == 1 else (
            {"year_min": p.years[0], "year_max": p.years[-1]} if p.years else {})
        calls.append(ToolCall("search_filings", {"query": p.text, **kw},
                              tools.search_filings(p.text, **kw)))
    if not calls:
        calls.append(ToolCall("none", {}, {"status": "not_found", "citations": [],
                                          "notes": ["no filings ingested or no year could be determined"]}))
    return calls


def overall_status(calls: list[ToolCall]) -> str:
    sts = [c.result.get("status", "error") for c in calls]
    for s in ("error", "ambiguous"):
        if s in sts:
            return s
    return "ok" if "ok" in sts else "not_found"


def collect_values(calls: list[ToolCall]) -> dict[str, str]:
    """Flatten results to 'year:casilla' -> value for golden-eval assertions."""
    out: dict[str, str] = {}
    for c in calls:
        r = c.result
        if c.name == "get_casilla" and r.get("value") is not None:
            out[f"{r['year']}:{r['casilla']}"] = r["value"]
        elif c.name == "find_casillas":
            out.update({f"{r['year']}:{m['casilla']}": m["value"] for m in r["matches"] if m["value"]})
        elif c.name == "compare_casillas":
            for s in r["series"]:
                for pt in s["points"]:
                    if pt["value"] is not None:
                        out[f"{pt['year']}:{pt['casilla']}"] = pt["value"]
        elif c.name == "summarize_casillas":
            for s in r["series"]:
                out.update({f"{pt['year']}:{pt['casilla']}": pt["value"] for pt in s["points"]
                            if pt["value"] is not None})
                out.update({f"{k}:{s['query']}": s[k] for k in ("total", "average") if s[k] is not None})
        elif c.name == "calculate_effective_tax_rate":
            for rt in r["rates"]:
                if rt["status"] == "ok":
                    out[f"{r['year']}:rate:{rt['name']}"] = rt["rate_pct"]
        elif c.name == "reconcile_filing" and r["status"] == "ok":
            out[f"{r['year']}:reconcile:all_passed"] = str(r["all_passed"]).lower()
    return out


def all_citations(calls: list[ToolCall]) -> list[dict]:
    seen, out = set(), []
    for c in calls:
        for ci in c.result.get("citations", []):
            k = (ci["year"], ci["source_file"], ci["page"], ci.get("casilla"))
            if k not in seen:
                seen.add(k)
                out.append(ci)
    return out
