"""Write what the dashboards draw to a small SQLite file, using only the deterministic tools.

Grafana reads this file and nothing else. No file names, filing labels or filing text go into it.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from src.mcp_servers.tax_rag_server import TaxTools
from src.viz.catalogue import ChartsConfig

TABLES = {
    "figures": "metric TEXT, topic TEXT, title TEXT, unit TEXT, position INTEGER, has_data INTEGER, coverage TEXT, "
               "meaning TEXT",
    "tax_points": "year INTEGER, time INTEGER, metric TEXT, title TEXT, topic TEXT, value REAL, value_text TEXT, "
                  "unit TEXT, status TEXT, note TEXT",
    "tax_sources": "year INTEGER, metric TEXT, casilla TEXT, page INTEGER",
    "results": "year INTEGER, outcome TEXT, label TEXT, value REAL, value_text TEXT",
    "boxes": "year INTEGER, casilla TEXT, official_name TEXT, value_text TEXT, page INTEGER",
    "checks": "year INTEGER, rule TEXT, result TEXT",
    "runs": "ts TEXT, time INTEGER, mode TEXT, model TEXT, latency_ms INTEGER, tool_calls INTEGER, status TEXT",
    "meta": "exported_at TEXT, schema_version INTEGER, dataset TEXT",
    "topics": "topic TEXT, title TEXT, position INTEGER",  # those with something to show
    "yoy": "year INTEGER, metric TEXT, value REAL",  # % change on the year before
    "versus": "year INTEGER, base INTEGER, metric TEXT, title TEXT, value_text TEXT, base_text TEXT, value REAL, "
              "delta REAL, pct REAL, delta_text TEXT, pct_text TEXT, status TEXT",  # any year against any other
    "takehome": "year INTEGER, metric TEXT, title TEXT, value REAL, value_text TEXT, gross_text TEXT, "
                "deducted_text TEXT, boxes TEXT, status TEXT",
    "shares": "year INTEGER, metric TEXT, title TEXT, value REAL, share REAL",
    "shares_total": "metric TEXT, title TEXT, value REAL, share REAL",
}
WIDE = {"grid": "TEXT", "heat_change": "REAL", "heat_share": "REAL"}  # one column per year held
RATE_TITLES = {"effective_rate_on_taxable_base": "Effective tax rate",
               "withholding_rate_on_gross_work_income": "Withholding rate on salary"}
RESULT_TITLE = "Result of the return"
NET_TITLES = {"net_work": "Money kept: salary", "net_capital": "Money kept: capital income",
              "net_gains": "Money kept: capital gains", "net_total": "Money kept: total"}


def _time(year: int) -> int:
    return int(datetime(year, 1, 1, tzinfo=UTC).timestamp())


def _float(text: str | None) -> float | None:
    return None if text is None else float(text)  # for drawing only; labels use the exact text


def _title(title: str, unit: str | None, topic: str) -> str:
    # the tax topic mixes amounts and percentages, so its titles carry the unit
    return title + (" (%)" if unit == "%" else " (€)" if unit and topic == "tax" else "")


def _cell(point: dict) -> str:
    """What a year holds for a figure, in a word."""
    if point["value"] is None:
        return "ambiguous" if point["status"] == "ambiguous" else "gap"
    amount = Decimal(point["value"])
    return "value" if amount > 0 else "below zero" if amount < 0 else "zero"


def _calculated(casilla: str | None) -> str | None:
    if casilla == "inferred":
        return "from the form: no sales"
    if casilla == "declared":
        return "declared by you: no sales"
    return "calculated: gains minus losses" if casilla and "-" in casilla else None


def outcome_of(value: str | None) -> str:
    """The return in words: a positive result is paid, a negative one is refunded."""
    if value is None:
        return "No value"
    amount = Decimal(value)
    return "To pay" if amount > 0 else "Refunded" if amount < 0 else "Nothing due"


def _box_name(tools: TaxTools, box: str, year: int) -> str:
    # never the filing's own label: it is text read from the user's file
    return tools.adapter.official_name(box, year) or tools.adapter.casilla_label(box)


def _meaning(tools: TaxTools, charts: ChartsConfig, metric: str, title: str, s: dict, lang: str) -> str:
    """Tooltip text: what the figure is, then the box and the form's own words for it."""
    out = f"{title}. {charts.text['meanings'][metric][lang]}"
    used = [p for p in s["points"] if p["value"] is not None]
    if used:
        last = used[-1]
        box = last["casilla"].split("-")[0]
        official = tools.adapter.official_name(box, last["year"])
        word = "Casilla" if lang == "es" else "Box"
        out += f" {word} {box} (Modelo 100, {last['year']})" + (f": «{official}»" if official else "")
    return out.replace("'", "’")  # the dashboards quote it inside a query


def _collect(tools: TaxTools, charts: ChartsConfig, lang: str) -> dict[str, list[tuple]]:
    spanish = charts.text["es"] if lang == "es" else {}
    words = spanish.get("words", {})

    def word(text: str | None) -> str | None:
        return words.get(text, text)

    def named(metric: str, english: str) -> str:
        return spanish["titles"][metric] if spanish else english

    years = tools.ledger.years()
    rows: dict[str, list[tuple]] = {name: [] for name in (*TABLES, *WIDE)}
    defined = set().union(*tools.adapter.alias_terms().values())  # term -> alias keys
    listed = [(t.key, m) for t in charts.topics for m in t.metrics
              if m in defined and m not in charts.hidden
              and tools.adapter.expand(m) == [m]]  # a group only repeats its parts
    series = tools.compare_casillas([m for _, m in listed], years)["series"]
    result_alias = next((a for a in charts.result if a in defined), None)

    def source(year: int, metric: str, casilla: str) -> None:
        for box in casilla.split("-"):
            fact = tools.ledger.get_fact(year, box)
            if fact:
                rows["tax_sources"].append((year, metric, box, fact.page))

    def points(metric: str, topic: str, name: str, s: dict) -> str | None:
        unit = next((tools.adapter.unit(p["casilla"], p["year"]) for p in s["points"] if p["value"] is not None), None)
        for p in s["points"]:
            rows["tax_points"].append((p["year"], _time(p["year"]), metric, _title(name, unit, topic), topic,
                                       _float(p["value"]), p["value"], unit, word(p["status"]),
                                       word(_calculated(p["casilla"]))))
            if p["value"] is not None:
                source(p["year"], metric, p["casilla"])
        return unit

    titles: dict[str, tuple[str, str]] = {}  # metric -> (topic, title), for figures with data
    for position, ((topic, metric), s) in enumerate(zip(listed, series, strict=True)):
        name = named(metric, charts.titles[metric])
        unit = points(metric, topic, name, s)
        values = [float(p["value"]) for p in s["points"] if p["value"] is not None]
        coverage = ("values" if any(values) else "zero" if values else
                    "ambiguous" if any(p["status"] == "ambiguous" for p in s["points"]) else "not_found")
        title = _title(name, unit, topic)
        rows["figures"].append((metric, topic, title, unit, position, int(coverage == "values"), word(coverage),
                                _meaning(tools, charts, metric, title, s, lang)))
        if coverage == "values":
            titles[metric] = (topic, _title(name, unit, topic))
            rows["grid"].append((_title(name, unit, topic), *(word(_cell(p)) for p in s["points"])))
        if metric == result_alias:
            result_title = named("result", RESULT_TITLE)
            points("result", "overview", result_title, s)
            for p in s["points"]:
                outcome = word(outcome_of(p["value"]))
                rows["results"].append((p["year"], outcome, f"{p['year']} · {outcome}", _float(p["value"]),
                                        p["value"]))
            titles["result"] = ("overview", result_title)

    for year in years:
        for rate in tools.calculate_effective_tax_rate(year)["rates"]:
            text = rate.get("rate_pct")
            rate_title = named(rate["name"], RATE_TITLES.get(rate["name"], rate["name"]))
            rows["tax_points"].append((year, _time(year), rate["name"], rate_title,
                                       "rates", _float(text), text, "%", word(rate["status"]), None))
            if text is not None:
                for used in rate["inputs"]["numerator"] + rate["inputs"]["denominator"]:
                    source(year, rate["name"], used["casilla"])
        rows["checks"] += [(year, c["rule"], c["result"]) for c in tools.reconcile_filing(year)["checks"]]
        rows["boxes"] += [
            (year, box, _box_name(tools, box, year), str(f.value), f.page)
            for box, f in sorted(tools.ledger.facts_for_year(year).items())]

    with_data = {topic for topic, _ in titles.values()}
    for position, t in enumerate(charts.topics):
        if t.key in with_data:
            title = spanish["phrases"][t.title] if spanish else t.title
            rows["topics"].append((t.key, title, position))
    # year-on-year change: each figure against the year before, as the tool computes it
    wanted = [m for m in charts.highlights if m in titles]
    for s in tools.compare_casillas(wanted, years)["series"]:
        changes = [None if s["status"] == "ambiguous" else _float(p["yoy_pct"]) for p in s["points"]]
        rows["yoy"] += [(year, s["query"], c) for year, c in zip(years, changes, strict=True)]
        rows["heat_change"].append((titles[s["query"]][1], *changes))

    net = {y["year"]: {p["query"]: p for p in y["parts"]} for y in tools.take_home(years)["years"]}
    net_titles = {m: named(m, NET_TITLES[m]) for m in NET_TITLES}
    for year, parts in net.items():
        for metric, p in parts.items():
            common = (word(p["status"]),)
            rows["takehome"].append((year, metric, net_titles[metric], _float(p["net"]), p["net"], p["gross"],
                                     p["deducted"], " ".join(p["casillas"]), *common))
            # the share kept, as its own series so it can be drawn
            rows["takehome"].append((year, metric.replace("net_", "kept_"), net_titles[metric],
                                     _float(p["kept_pct"]), p["kept_pct"], None, None, None, *common))

    compared = [m for m in titles if m != "result"]  # every figure with data, not only the highlights
    for year, base in ((a, b) for a in years for b in years if a != b):
        out = tools.versus(compared, year, base)
        for s in (*out["series"], *out["rates"]):
            title = titles[s["query"]][1] if s["query"] in titles else named(
                s["query"], RATE_TITLES.get(s["query"], s["query"]))
            rows["versus"].append((year, base, s["query"], title, s["value"], s["base_value"], _float(s["value"]),
                                   _float(s["delta"]), _float(s["pct"]), s["delta"], s["pct"],
                                   word(s["status"])))
        for metric, title in net_titles.items():
            change = tools.versus_values(net[year][metric]["net"], net[base][metric]["net"])
            v, b = net[year][metric]["net"], net[base][metric]["net"]
            rows["versus"].append((year, base, metric, title, v, b, _float(v), _float(change["delta"]),
                                   _float(change["pct"]), change["delta"], change["pct"],
                                   word("ok" if change["delta"] is not None else "not_found")))

    mix = [m for m in charts.income_mix if m in titles]
    composed = tools.composition(mix, years)
    by_metric: dict[str, dict[int, float]] = {m: {} for m in mix}
    for y in composed["years"]:
        for p in y["parts"]:
            by_metric[p["query"]][y["year"]] = _float(p["share_pct"])
            rows["shares"].append((y["year"], p["query"], titles[p["query"]][1], _float(p["value"]),
                                   _float(p["share_pct"])))
    rows["heat_share"] = [(titles[m][1], *(by_metric[m].get(y) for y in years)) for m in mix]
    rows["shares_total"] = [(p["query"], titles[p["query"]][1], _float(p["value"]), _float(p["share_pct"]))
                            for p in composed["total"]]
    return rows


def export_metrics(tools: TaxTools, charts: ChartsConfig, out: Path, *,
                   runs: list[dict], dataset: str, lang: str = "en") -> dict[str, int]:
    """Rebuild `out` atomically and return the row count per table. An empty ledger raises ValueError."""
    if not tools.ledger.years():
        raise ValueError("no filings in the ledger: run `make ingest` first")
    rows = _collect(tools, charts, lang)
    rows["runs"] = [(r["ts"], int(datetime.fromisoformat(r["ts"]).timestamp()), r["mode"], r["model"],
                     r["latency_ms"], r["tool_calls"], r["status"]) for r in sorted(runs, key=lambda r: r["ts"])]
    rows["meta"] = [(datetime.now(UTC).isoformat(timespec="seconds"), tools.ledger.version, dataset)]

    out.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=out.parent, suffix=".tmp")
    os.close(handle)
    try:
        conn = sqlite3.connect(tmp)
        with conn:
            years = ", ".join(f'"{y}" TEXT' for y in tools.ledger.years())  # one column per year held
            first = "Concepto" if lang == "es" else "Figure"
            wide = {name: f"{first} TEXT, {years.replace(' TEXT', f' {kind}')}" for name, kind in WIDE.items()}
            for name, columns in {**TABLES, **wide}.items():
                conn.execute(f"CREATE TABLE {name} ({columns})")
                if rows[name]:
                    marks = ",".join("?" * len(rows[name][0]))
                    conn.executemany(f"INSERT INTO {name} VALUES ({marks})", rows[name])
        conn.close()
        os.chmod(tmp, 0o644)  # the Grafana container runs as another user
        os.replace(tmp, out)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return {name: len(r) for name, r in rows.items()}
