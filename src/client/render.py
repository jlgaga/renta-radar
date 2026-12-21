"""Markdown / CSV rendering of tool results. Numbers are shown exactly as the ledger returns them."""
from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

from src.client.planner import ToolCall, all_citations


def _tbl(headers: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


def _s(v) -> str:
    return "—" if v is None else str(v)


def _n(value: str, signed: bool = False) -> str:
    return format(Decimal(value), "+," if signed else ",")


def _sentence(query: str, points: list[dict], stats: dict, status: str, with_total: bool) -> str:
    name = query.replace("_", " ").capitalize()
    if status == "ambiguous":
        return f"**{name}**: matches more than one box, so no figures are summarised. See the table."
    have = [p for p in points if p["value"] is not None]
    if not have:
        return f"**{name}**: no value in any of the years asked."
    first, last = have[0], have[-1]
    pct = stats["unit"] == "%"
    unit = "%" if pct else ""

    def at(p: dict) -> str:
        return f"{_n(p['value'])}{unit} ({p['year']}, casilla {p['casilla']})"

    if len(have) == 1:
        text = f"**{name}**: {at(first)}, the only year with a value."
    else:
        change = f"change {_n(stats['change'], signed=True)}{' percentage points' if pct else ''}"
        if not pct and last.get("cumulative_pct") is not None:
            change += f" ({_n(last['cumulative_pct'], signed=True)}%)"
        ends = {k: f"{_n(stats[k]['value'])}{unit} ({', '.join(map(str, stats[k]['years']))})"
                for k in ("highest", "lowest")}
        text = (f"**{name}, {first['year']}–{last['year']}** ({len(have)} years with a value): "
                f"from {at(first)} to {at(last)}, {change}. Average {_n(stats['average'])}{unit}; "
                f"highest {ends['highest']}, lowest {ends['lowest']}.")
        if with_total and stats["total"] is not None:
            text += f" Total {_n(stats['total'])}."
    missing = [str(p["year"]) for p in points if p["value"] is None]
    if missing:
        text += f" No value for {', '.join(missing)}."
    return text


def narrate(calls: list[ToolCall]) -> str:
    """Plain-language summary of multi-year results, built from tool output only ("" otherwise)."""
    out = []
    for c in calls:
        if c.name not in ("compare_casillas", "summarize_casillas"):
            return ""
        total = c.name == "summarize_casillas"
        for s in c.result["series"]:
            out.append(_sentence(s["query"], s["points"], s.get("stats", s), s["status"], total))
    return "\n\n".join(out)


def render_calls(calls: list[ToolCall]) -> str:
    parts: list[str] = []
    for c in calls:
        r = c.result
        st = r.get("status")
        if c.name == "get_casilla":
            if st == "ok":
                parts.append(f"**{r['year']} · casilla {r['casilla']}** ({r.get('official_name') or r['label']}): "
                             f"**{r['value']} {r['currency']}**")
            elif st == "ambiguous":
                cands = ", ".join(f"{x['casilla']} ({x['label']})" for x in r["candidates"])
                parts.append(f"**{r['year']} · {r['query']}**: AMBIGUOUS — could be {cands}. "
                             "Ask again with a casilla code.")
            else:
                parts.append(f"**{r['year']} · {r['query']}**: NOT FOUND")
        elif c.name == "find_casillas":
            parts.append(f"**{r['year']} · boxes matching by name** — {st}")
            if r["matches"]:
                parts.append(_tbl(["Casilla", "Official name", "Value"],
                                  [[m["casilla"], m["official_name"], _s(m["value"])] for m in r["matches"]]))
        elif c.name == "compare_casillas":
            for s in r["series"]:
                parts.append(f"**{s['query']}** — {s['status']}")
                rows = [[str(p["year"]), _s(p["casilla"]), _s(p["value"]), _s(p["delta"]),
                         _s(p["yoy_pct"]), _s(p["cumulative_pct"])] if p["status"] != "ambiguous"
                        else [str(p["year"]), "ambiguous", "—", "—", "—", "—"] for p in s["points"]]
                parts.append(_tbl(["Year", "Casilla", "Value", "Δ vs prev", "YoY %", "Cumulative %"], rows))
        elif c.name == "summarize_casillas":
            for s in r["series"]:
                parts.append(f"**{s['query']}** — {s['status']}")
                parts.append(_tbl(["Year", "Casilla", "Value"],
                                  [[str(p["year"]), _s(p["casilla"]), _s(p["value"])] for p in s["points"]]))
                if s["years_used"]:
                    stats = [["Total", _s(s["total"]), "—"], ["Average", s["average"], "—"]] + [
                        [k.title(), s[k]["value"], ", ".join(map(str, s[k]["years"]))]
                        for k in ("highest", "lowest")]
                    parts.append(_tbl([f"Over {len(s['years_used'])} year(s), {s['unit']}", "Value", "Year"], stats))
        elif c.name == "calculate_effective_tax_rate":
            parts.append(f"**Effective rates {r['year']}** — {st}")
            if r["rates"]:
                parts.append(_tbl(["Rate", "Numerator", "Denominator", "%"],
                                  [[x["name"], _s(x.get("numerator")), _s(x.get("denominator")),
                                    _s(x.get("rate_pct") or x.get("status"))] for x in r["rates"]]))
        elif c.name == "reconcile_filing":
            if st != "ok":
                parts.append(f"**Reconciliation {r['year']}**: NOT FOUND")
                continue
            parts.append(f"**Reconciliation {r['year']}** — "
                         f"{'all checks pass' if r['all_passed'] else 'DISCREPANCIES FOUND'}")
            parts.append(_tbl(["Check", "Result", "LHS", "RHS", "Diff"],
                              [[x["rule"], x["result"], _s(x.get("lhs_total")), _s(x.get("rhs_total")),
                                _s(x.get("difference"))] for x in r["checks"]]))
        elif c.name == "search_filings":
            if st != "ok":
                parts.append("No matching passages found.")
            for h in r.get("hits", []):
                parts.append(f"- ({h['year']}, {h['source_file']} p.{h['page']}, {h['section']}) "
                             f"{h['snippet'][:160].replace(chr(10), ' ')}…")
        else:
            parts.append("; ".join(r.get("notes", [])) or "no result")
        notes = [n for n in r.get("notes", []) if n]
        if notes:
            parts.append("_notes: " + "; ".join(notes) + "_")
    return "\n\n".join(parts)


def render_sources(calls: list[ToolCall]) -> str:
    cites = all_citations(calls)
    if not cites:
        return "Sources: none (no verified data matched)"
    lines = [f"- {c['year']} · {c['source_file']} · p.{c['page']} · casilla {c.get('casilla') or '—'}"
             + (f" · \"{c['raw_label']}\"" if c.get("raw_label") else "") for c in cites]
    return "Sources:\n" + "\n".join(lines)


def export_csv(calls: list[ToolCall], path: Path) -> int:
    rows: list[list[str]] = []
    for c in calls:
        r = c.result
        if c.name == "compare_casillas":
            for s in r["series"]:
                for p in s["points"]:
                    rows.append([s["query"], str(p["year"]), _s(p["casilla"]), _s(p["value"]),
                                 _s(p["delta"]), _s(p["yoy_pct"]), _s(p["cumulative_pct"])])
        elif c.name == "get_casilla" and r.get("status") == "ok":
            rows.append([r["query"], str(r["year"]), r["casilla"], r["value"], "", "", ""])
    if not rows:
        raise ValueError("nothing to export: CSV supports get/compare results only")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["query", "year", "casilla", "value", "delta", "yoy_pct", "cumulative_pct"])
        w.writerows(rows)
    return len(rows)
