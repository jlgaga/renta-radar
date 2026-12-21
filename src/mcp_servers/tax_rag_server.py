"""FastMCP server exposing deterministic tax tools over the SQLite ledger.

All arithmetic happens here with `Decimal` (never in the LLM). Every result carries:
  status: ok | not_found | ambiguous | error, citations: [...], notes: [...]
Run over stdio:  uv run python -m src.mcp_servers.tax_rag_server
"""
from __future__ import annotations

import functools
import os
import threading
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from src.adapters.base import DeclarationAdapter
from src.config import Settings, load_declared, load_settings
from src.ingestion.pii_scrubber import strip_filing_text
from src.ingestion.positional_parser import UNNAMED
from src.storage.qdrant_store import QdrantStore, SearchFilters
from src.storage.retrieval import hybrid_search
from src.storage.sqlite_db import Fact, Ledger

CENT = Decimal("0.01")
MAX_NAME_MATCHES = 8  # per year


def _pct(num: Decimal, den: Decimal) -> str | None:
    """num/den*100 to 2dp. Uses |den| so sign reflects direction of change. None if den == 0."""
    if den == 0:
        return None
    return str((num / abs(den) * 100).quantize(CENT, rounding=ROUND_HALF_UP))


def _stats(points: list[dict], unit: str | None) -> dict:
    """Total, mean, extremes and first-to-last change of the years that have a value."""
    values = {p["year"]: Decimal(p["value"]) for p in points if p["value"] is not None}
    out: dict[str, Any] = {"unit": unit, "years_used": sorted(values), "total": None, "average": None,
                           "highest": None, "lowest": None, "change": None}
    if not values:
        return out
    total = sum(values.values(), Decimal(0))
    out["average"] = str((total / len(values)).quantize(CENT, rounding=ROUND_HALF_UP))
    out["total"] = None if unit == "%" else str(total)
    out["change"] = str(values[max(values)] - values[min(values)])
    for key, pick in (("highest", max(values.values())), ("lowest", min(values.values()))):
        out[key] = {"value": str(pick), "years": sorted(y for y, v in values.items() if v == pick)}
    return out


@dataclass
class Lookup:
    status: str  # ok | not_found | ambiguous
    fact: Fact | None = None
    casilla: str | None = None
    candidates: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    inputs: tuple[Fact, ...] = ()  # the stored boxes behind a calculated fact


class TaxTools:
    def __init__(
        self,
        ledger: Ledger,
        adapter: DeclarationAdapter,
        *,
        store: QdrantStore | None = None,
        embedder: Any = None,
        retrieval_cfg: dict | None = None,
        no_sales: tuple[int, ...] = (),
    ):
        self.no_sales = frozenset(no_sales)
        self.ledger = ledger
        self.adapter = adapter
        self.store = store
        self.embedder = embedder
        self.retrieval_cfg = retrieval_cfg or {"top_k": 5, "rrf_k": 60}

    # --- shared lookup -------------------------------------------------------------------
    def _lookup(self, year: int, query: str) -> Lookup:
        res = self.adapter.resolve(query, year)
        notes = list(res.notes)
        if res.status == "not_found":
            return Lookup("not_found", notes=notes)
        if res.status == "ambiguous":
            return Lookup("ambiguous", candidates=list(res.casillas), notes=notes)
        code = res.casillas[0]
        if year not in self.ledger.years():
            return Lookup("not_found", casilla=code, notes=[*notes, f"no filing ingested for {year}"])
        fact = self.ledger.get_fact(year, code)
        if fact is None:
            alt = self.adapter.remap(code, year)
            if alt is not None:
                fact = self.ledger.get_fact(year, alt.casillas[0])
                if fact is not None:
                    return Lookup("ok", fact, fact.casilla, notes=[*notes, *alt.notes])
            loss = self._net_loss(year, query, code)
            if loss is not None:
                return Lookup("ok", loss[0], loss[0].casilla, notes=[*notes, loss[1]], inputs=loss[2])
            shown = self._form_shows_no_sales(year, query, code)
            if shown is not None:
                note = (f"{year}: casilla {code} is empty; zero worked out from the form, which has no sales box "
                        "and a savings base made of capital income alone")
                return Lookup("ok", shown[0], shown[0].casilla, notes=[*notes, note], inputs=shown[1])
            declared = self._declared_no_sales(year, query, code)
            if declared is not None:
                note = f"{year}: casilla {code} is empty; zero because no sales that year, as declared by you"
                return Lookup("ok", declared, declared.casilla, notes=[*notes, note])
            return Lookup("not_found", casilla=code, notes=[*notes, f"casilla {code} absent from {year} filing"])
        return Lookup("ok", fact, code, notes=notes)

    def _net_loss(self, year: int, query: str, code: str) -> tuple[Fact, str, tuple[Fact, ...]] | None:
        """Gains total minus losses total, for an empty net box asked for by name (not by number).

        Only when both totals are stored and the result is negative; a missing total is never zero.
        """
        if query.strip().isdigit():
            return None
        for net, (gains, losses) in self.adapter.net_loss_fallbacks().items():
            if code not in self.adapter.resolve(net, year).casillas:
                continue
            box = self.adapter.net_loss_box(net, year)
            declared = self.ledger.get_fact(year, box) if box else None
            if declared:
                fact = replace(declared, value=-abs(declared.value))
                note = f"{year}: box {code} is empty; the form declares this negative balance in casilla {box}"
                return fact, note, (declared,)
            boxes = [self.adapter.resolve(a, year) for a in (gains, losses)]
            facts = [self.ledger.get_fact(year, b.casillas[0]) for b in boxes if b.status == "ok"]
            if len(facts) != 2 or None in facts:
                return None
            g, lost = facts
            value = g.value - abs(lost.value)
            if value >= 0:
                return None
            fact = replace(g, casilla=f"{g.casilla}-{lost.casilla}", value=value,
                           raw_label="Net savings loss (gains total minus losses total)")
            note = (f"{year}: box {code} is empty; net loss calculated as casilla {g.casilla} "
                    f"minus casilla {lost.casilla}")
            return fact, note, (g, lost)
        return None

    def _asks_for_gains(self, year: int, query: str, code: str) -> bool:
        """A name (never a box number) for gains, or for what was withheld on them."""
        aliases = ("capital_gains_savings", "capital_gains_withholding")
        return not query.strip().isdigit() and any(code in self.adapter.resolve(a, year).casillas for a in aliases)

    def _stored(self, year: int, alias: str) -> Fact | None:
        res = self.adapter.resolve(alias, year)
        return self.ledger.get_fact(year, res.casillas[0]) if res.status == "ok" else None

    def _form_shows_no_sales(self, year: int, query: str, code: str) -> tuple[Fact, tuple[Fact, ...]] | None:
        """Zero when the form itself leaves no room for a sale.

        No gains or losses box of any kind, and the savings tax base equals the capital income, so no
        gain went into it. A loss would not show in the base: only its boxes would, hence both tests.
        """
        if not self._asks_for_gains(year, query, code):
            return None
        boxes = ("capital_gains_savings", "capital_gains_general", "savings_gains_sum", "savings_losses_sum")
        if any(self._stored(year, a) for a in boxes) or self.adapter.net_loss_box("capital_gains_savings", year) \
                and self.ledger.get_fact(year, self.adapter.net_loss_box("capital_gains_savings", year)):
            return None
        base, income = self._stored(year, "base_ahorro"), self._stored(year, "capital_income_savings_net")
        if base is None or income is None or base.value != income.value:
            return None
        zero = replace(base, casilla="inferred", value=Decimal("0.00"), raw_label="No sales, worked out from the form")
        return zero, (base, income)

    def _declared_no_sales(self, year: int, query: str, code: str) -> Fact | None:
        """Zero for gains, and what was withheld on them, in a year the user says had no sales.

        For the years the form cannot show it on its own; not if it holds a gains or losses total.
        """
        if year not in self.no_sales or not self._asks_for_gains(year, query, code):
            return None
        if any(self._stored(year, a) for a in ("savings_gains_sum", "savings_losses_sum")):
            return None
        return Fact(year=year, casilla="declared", value=Decimal("0.00"), raw_label="No sales, declared by you",
                    source_file="declared.yaml", page=0, extraction_confidence=1.0, filing_type="declared",
                    filing_version=0)

    def _cite(self, fact: Fact) -> dict:
        """Citation; a box the parser could not name takes its official name."""
        cite = fact.citation()
        if fact.raw_label == UNNAMED:
            cite["raw_label"] = self.adapter.official_name(fact.casilla, fact.year) or UNNAMED
        return cite

    # --- tools ---------------------------------------------------------------------------
    def get_casilla(self, year: int, casilla_or_alias: str) -> dict:
        """Exact value of one casilla (or alias, e.g. 'salary') for a tax year, with citations.

        Returns status ok | not_found | ambiguous. Never estimates: absent data -> not_found.
        """
        lk = self._lookup(year, casilla_or_alias)
        out: dict[str, Any] = {"status": lk.status, "year": year, "query": casilla_or_alias,
                               "citations": [], "notes": lk.notes}
        if lk.status == "ambiguous":
            out["candidates"] = [
                {"casilla": c, "label": self.adapter.casilla_label(c) or self.adapter.official_name(c, year)}
                for c in lk.candidates]
        if lk.fact:
            f = lk.fact
            out.update(casilla=f.casilla, label=self.adapter.casilla_label(f.casilla) or f.raw_label,
                       value=str(f.value), currency=self.adapter.unit(f.casilla, year), filing_type=f.filing_type,
                       filing_version=f.filing_version, citations=[self._cite(x) for x in lk.inputs or (f,)],
                       official_name=self.adapter.official_name(f.casilla, year))
        return out

    def find_casillas(self, query: str, year: int) -> dict:
        """Boxes whose official name matches `query` (Spanish words), with the value where the filing
        has one. Lists candidates; it never picks one or adds them up."""
        out: dict[str, Any] = {"status": "not_found", "year": year, "query": query, "matches": [],
                               "citations": [], "notes": []}
        if year not in self.ledger.years():
            out["notes"].append(f"no filing ingested for {year}")
            return out
        facts = self.ledger.facts_for_year(year)
        found = sorted(self.adapter.search_names(query, year), key=lambda m: (m[0] not in facts, m[0]))
        for box, name in found[:MAX_NAME_MATCHES]:
            fact = facts.get(box)
            out["matches"].append({"casilla": box, "official_name": name,
                                   "value": str(fact.value) if fact else None})
            if fact:
                out["status"] = "ok"
                out["citations"].append(self._cite(fact))
        if len(found) > MAX_NAME_MATCHES:
            out["notes"].append(f"{year}: {len(found) - MAX_NAME_MATCHES} more boxes match; use more words")
        return out

    def compare_casillas(self, casillas_or_aliases: list[str], years: list[int]) -> dict:
        """Year-by-year values with deltas and YoY / cumulative % change (safe on zero/missing).

        `delta`/`yoy_pct` compare with the previous requested year; `cumulative_pct` compares with the
        first requested year that has a value. % uses |base|; a zero or missing base gives null.
        """
        ys = sorted(set(years))
        notes: list[str] = []
        citations: list[dict] = []
        series: list[dict] = []
        for q in casillas_or_aliases:
            points: list[dict] = []
            statuses: list[str] = []
            prev: Decimal | None = None
            base: Decimal | None = None
            for y in ys:
                lk = self._lookup(y, q)
                statuses.append(lk.status)
                notes += [n for n in lk.notes if n not in notes]
                pt: dict[str, Any] = {"year": y, "status": lk.status, "casilla": lk.casilla,
                                      "value": None, "delta": None, "yoy_pct": None,
                                      "cumulative_pct": None}
                if lk.status == "ambiguous":
                    pt["candidates"] = lk.candidates
                if lk.fact:
                    v = lk.fact.value
                    note = "average rates are percentages: delta is in percentage points"
                    if self.adapter.unit(lk.fact.casilla, y) == "%" and note not in notes:
                        notes.append(note)
                    pt["value"] = str(v)
                    citations += [self._cite(x) for x in lk.inputs or (lk.fact,)]
                    if prev is not None:
                        pt["delta"] = str(v - prev)
                        pt["yoy_pct"] = "0.00" if v == prev else _pct(v - prev, prev)
                    if base is not None:
                        pt["cumulative_pct"] = "0.00" if v == base else _pct(v - base, base)
                    if base is None:
                        base = v
                    prev = v
                else:
                    prev = None  # missing year breaks the YoY chain (no guessing)
                points.append(pt)
            if "ambiguous" in statuses:
                st = "ambiguous"
            elif all(s == "not_found" for s in statuses):
                st = "not_found"
            else:
                st = "ok"
            have = [p for p in points if p["value"] is not None] if st == "ok" else []
            unit = self.adapter.unit(have[0]["casilla"], have[0]["year"]) if have else None
            series.append({"query": q, "status": st, "points": points, "stats": _stats(have, unit)})
        for s in series:
            for pt in s["points"]:
                if pt["value"] is not None and pt["yoy_pct"] is None and pt["delta"] is not None:
                    notes.append(f"{s['query']} {pt['year']}: % change undefined (zero base)")
        if any(s["status"] == "ambiguous" for s in series):
            status = "ambiguous"
        elif all(s["status"] == "not_found" for s in series):
            status = "not_found"
        else:
            status = "ok"
        return {"status": status, "years": ys, "series": series,
                "citations": _dedupe(citations), "notes": notes}

    @staticmethod
    def versus_values(value: str | None, base: str | None) -> dict:
        """Difference and % change of two amounts already computed; empty when either is missing."""
        if value is None or base is None:
            return {"delta": None, "pct": None}
        diff = Decimal(value) - Decimal(base)
        return {"delta": str(diff), "pct": "0.00" if diff == 0 else _pct(diff, Decimal(base))}

    def versus(self, aliases: list[str], year: int, base: int) -> dict:
        """`year` measured against `base`, which may be earlier or later. Rates differ in points."""
        cmp = self.compare_casillas(aliases, [year, base])
        series = []
        for s in cmp["series"]:
            points = {p["year"]: p for p in s["points"]}
            v, b = points[year]["value"], points[base]["value"]
            delta = pct = None
            if s["status"] != "ambiguous" and v is not None and b is not None:
                diff = Decimal(v) - Decimal(b)
                delta, pct = str(diff), "0.00" if diff == 0 else _pct(diff, Decimal(b))
            series.append({"query": s["query"], "value": v, "base_value": b, "delta": delta, "pct": pct,
                           "status": "ambiguous" if s["status"] == "ambiguous" else
                           "ok" if delta is not None else "not_found"})
        then = {r["name"]: r.get("rate_pct") for r in self.calculate_effective_tax_rate(base)["rates"]}
        rates = []
        for r in self.calculate_effective_tax_rate(year)["rates"]:
            v, b = r.get("rate_pct"), then.get(r["name"])
            delta = None if v is None or b is None else str(Decimal(v) - Decimal(b))
            rates.append({"query": r["name"], "value": v, "base_value": b, "delta": delta, "pct": None,
                          "status": "ok" if delta is not None else "not_found"})
        return {"status": cmp["status"], "year": year, "base": base, "series": series, "rates": rates,
                "citations": cmp["citations"], "notes": cmp["notes"]}

    def take_home(self, years: list[int]) -> dict:
        """Money kept per year: each source less what was withheld, and the total less the year's tax.

        Calculated from boxes, not a box itself. A box that is missing leaves the result empty and is
        named in `missing`. General-base gains are added only in the years that declare them.
        """
        tax = "cuota_resultante" if self.adapter.expand("cuota_resultante") and any(
            self._lookup(y, "cuota_resultante").fact for y in years) else "cuota_liquida"
        recipes = {
            "net_work": (["work_income_gross"], ["social_security", "salary_withholding"]),
            "net_capital": (["capital_income_savings_net"], ["capital_withholding"]),
            "net_gains": (["capital_gains_savings"], ["capital_gains_withholding"]),
            "net_total": (["work_income_gross", "capital_income_savings_net", "capital_gains_savings"],
                          ["social_security", tax]),
        }
        out, citations = [], []
        for year in sorted(set(years)):
            parts = []
            for name, (income, deducted) in recipes.items():
                found = {a: self._lookup(year, a) for a in (*income, *deducted)}
                missing = [a for a, lk in found.items() if lk.status != "ok"]
                unwithheld = self._nothing_withheld_on_gains(year) if missing == ["capital_gains_withholding"] else None
                if unwithheld:
                    del found[missing.pop()]
                part = {"query": name, "gross": None, "deducted": None, "net": None, "kept_pct": None,
                        "missing": missing, "casillas": [lk.casilla for lk in found.values() if lk.fact],
                        "status": "not_found" if missing else "ok"}
                if not missing:
                    extra = self._lookup(year, "capital_gains_general") if name == "net_total" else None
                    gross = sum((found[a].fact.value for a in income), Decimal(0))
                    if extra is not None and extra.status == "ok":
                        gross += extra.fact.value
                        part["casillas"].append(extra.casilla)
                    paid = sum((found[a].fact.value for a in deducted if a in found), Decimal(0))
                    part |= {"gross": str(gross), "deducted": str(paid), "net": str(gross - paid),
                             "kept_pct": _pct(gross - paid, gross) if gross > 0 else None}
                    if unwithheld:
                        part["casillas"].append(unwithheld.casilla)
                    for lk in (*found.values(), *([unwithheld] if unwithheld else [])):
                        citations += [self._cite(x) for x in lk.inputs or (lk.fact,)]
                parts.append(part)
            out.append({"year": year, "parts": parts})
        return {"status": "ok" if citations else "not_found", "years": out, "citations": _dedupe(citations)}

    def _nothing_withheld_on_gains(self, year: int):
        """The total-withholdings lookup when salary and capital make up all of it, so gains had none."""
        total, salary, capital = (self._lookup(year, a) for a in (
            "withholdings_total", "salary_withholding", "capital_withholding"))
        if any(lk.status != "ok" for lk in (total, salary, capital)):
            return None
        return total if total.fact.value == salary.fact.value + capital.fact.value else None

    def composition(self, aliases: list[str], years: list[int]) -> dict:
        """Each alias as a share (%) of the positive amounts declared, per year and over all years.

        Losses, zeros and missing values are not netted or estimated: they are listed in `left_out`.
        """
        cmp = self.compare_casillas(aliases, years)

        def parts(values: dict[str, Decimal]) -> list[dict]:
            whole = sum(values.values(), Decimal(0))
            return [{"query": q, "value": str(v), "share_pct": _pct(v, whole)} for q, v in values.items()]

        out: list[dict] = []
        totals: dict[str, Decimal] = {}
        for i, year in enumerate(cmp["years"]):
            found = {s["query"]: s["points"][i]["value"] for s in cmp["series"]}
            values = {q: Decimal(v) for q, v in found.items() if v is not None and Decimal(v) > 0}
            for q, v in values.items():
                totals[q] = totals.get(q, Decimal(0)) + v
            out.append({"year": year, "parts": parts(values), "left_out": [q for q in found if q not in values]})
        return {"status": cmp["status"], "years": out, "total": parts(totals),
                "citations": cmp["citations"], "notes": cmp["notes"]}

    def summarize_casillas(self, casillas_or_aliases: list[str], years: list[int]) -> dict:
        """Total, average, highest and lowest of each casilla or alias across years, with citations.

        Only years with a stored value are used; the others are listed in `missing_years`. Percentages
        are averaged (simple mean) but not added up. Ambiguous queries get no statistics.
        """
        cmp = self.compare_casillas(casillas_or_aliases, years)
        notes: list[str] = list(cmp["notes"])
        series: list[dict] = []
        for s in cmp["series"]:
            stats = s["stats"]
            out: dict[str, Any] = {
                "query": s["query"], "status": s["status"],
                "points": [{k: p[k] for k in ("year", "status", "casilla", "value", "cumulative_pct")}
                           for p in s["points"]],
                "missing_years": [y for y in cmp["years"] if y not in stats["years_used"]], **stats,
            }
            if stats["years_used"]:
                note = "average of percentages is a simple mean, not weighted by the amounts"
                if stats["unit"] == "%" and note not in notes:
                    notes.append(note)
                if out["missing_years"]:
                    gone = ", ".join(map(str, out["missing_years"]))
                    notes.append(f"{s['query']}: no value for {gone}; statistics use the other years only")
            series.append(out)
        return {"status": cmp["status"], "years": cmp["years"], "series": series,
                "citations": cmp["citations"], "notes": notes}

    def calculate_effective_tax_rate(self, year: int) -> dict:
        """Effective/withholding rates from underlying casillas, with exact inputs and citations."""
        if year not in self.ledger.years():
            return {"status": "not_found", "year": year, "rates": [], "citations": [],
                    "notes": [f"no filing ingested for {year}"]}
        citations: list[dict] = []
        notes: list[str] = []
        rates: list[dict] = []
        for spec in self.adapter.rate_specs():
            entry: dict[str, Any] = {"name": spec.name, "description": spec.description}
            inputs: dict[str, list[dict]] = {"numerator": [], "denominator": []}
            missing: list[str] = []
            sums = {"numerator": Decimal(0), "denominator": Decimal(0)}
            for side, aliases in (("numerator", spec.numerator), ("denominator", spec.denominator)):
                for a in aliases:
                    lk = self._lookup(year, a)
                    if lk.fact is None:
                        missing.append(f"{a} ({lk.status})")
                        continue
                    sums[side] += lk.fact.value
                    inputs[side].append({"alias": a, "casilla": lk.fact.casilla, "value": str(lk.fact.value)})
                    citations.append(self._cite(lk.fact))
                    notes += [n for n in lk.notes if n not in notes]
            entry["inputs"] = inputs
            if missing:
                entry.update(status="not_found", missing=missing)
            elif sums["denominator"] == 0:
                entry.update(status="error", note="zero denominator; rate undefined")
            else:
                ratio = sums["numerator"] / sums["denominator"]
                entry.update(status="ok", numerator=str(sums["numerator"]),
                             denominator=str(sums["denominator"]),
                             ratio=str(ratio.quantize(Decimal("0.000001"))),
                             rate_pct=str((ratio * 100).quantize(CENT, rounding=ROUND_HALF_UP)))
            rates.append(entry)
        status = "ok" if any(r["status"] == "ok" for r in rates) else "not_found"
        return {"status": status, "year": year, "rates": rates,
                "citations": _dedupe(citations), "notes": notes}

    def reconcile_filing(self, year: int) -> dict:
        """Check expected casilla relationships (sums, inequalities) and list discrepancies."""
        if year not in self.ledger.years():
            return {"status": "not_found", "year": year, "checks": [], "discrepancies": [],
                    "citations": [], "notes": [f"no filing ingested for {year}"]}
        citations: list[dict] = []
        notes: list[str] = []
        checks: list[dict] = []

        def total(aliases, signs=()) -> tuple[Decimal | None, list[dict], list[str]]:
            t, used, miss = Decimal(0), [], []
            for i, a in enumerate(aliases):
                lk = self._lookup(year, a)
                if lk.fact is None:
                    miss.append(f"{a} ({lk.status})")
                    continue
                sign = signs[i] if signs else 1
                t += sign * lk.fact.value
                used.append({"alias": a, "casilla": lk.fact.casilla, "value": str(lk.fact.value)})
                citations.append(self._cite(lk.fact))
                notes.extend(n for n in lk.notes if n not in notes)
            return (None if miss else t), used, miss

        for rule in self.adapter.reconcile_rules():
            lt, lused, lmiss = total(rule.lhs)
            rt, rused, rmiss = total(rule.rhs, rule.rhs_sign)
            chk: dict[str, Any] = {"rule": rule.name, "description": rule.description,
                                   "lhs": lused, "rhs": rused}
            if lt is None or rt is None:
                chk.update(result="skipped", missing=lmiss + rmiss)
            elif rule.kind == "sum_equals":
                diff = lt - rt
                chk.update(result="pass" if abs(diff) <= rule.tolerance else "fail",
                           lhs_total=str(lt), rhs_total=str(rt), difference=str(diff))
            else:  # lte
                chk.update(result="pass" if lt <= rt else "fail",
                           lhs_total=str(lt), rhs_total=str(rt), difference=str(lt - rt))
            checks.append(chk)
        disc = [c for c in checks if c["result"] == "fail"]
        return {"status": "ok", "year": year, "all_passed": not disc,
                "skipped": [c["rule"] for c in checks if c["result"] == "skipped"],
                "checks": checks, "discrepancies": disc,
                "citations": _dedupe(citations), "notes": notes}

    def search_filings(self, query: str, year: int | None = None, year_min: int | None = None,
                       year_max: int | None = None, section: str | None = None,
                       casilla: str | None = None, top_k: int | None = None) -> dict:
        """Hybrid (dense + lexical) passage search with metadata filters. Returns cited snippets."""
        k = top_k or self.retrieval_cfg["top_k"]
        out = hybrid_search(self.ledger, query, SearchFilters(year, year_min, year_max, section, casilla),
                            k=k, rrf_k=self.retrieval_cfg["rrf_k"], store=self.store, embedder=self.embedder)
        cites = [{"year": h["year"], "source_file": h["source_file"], "page": h["page"],
                  "casilla": h["casillas"][0] if h["casillas"] else None, "raw_label": h["section"],
                  "extraction_confidence": None} for h in out.hits]
        return {"status": "ok" if out.hits else "not_found", "hits": out.hits,
                "citations": cites, "notes": out.notes}


def _dedupe(cites: list[dict]) -> list[dict]:
    seen, out = set(), []
    for c in cites:
        key = (c["year"], c["source_file"], c["page"], c["casilla"])
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out


def make_tools(settings: Settings, *, with_vectors: bool = True) -> TaxTools:
    from src.adapters import get_adapter

    adapter = get_adapter(settings.raw["adapter"], settings.aliases_path)
    ledger = Ledger(settings.db_path)
    store = embedder = None
    if with_vectors:
        from src.ingestion.embedder import get_embedder

        emb_cfg = settings.embeddings
        emb = get_embedder(emb_cfg)
        st = QdrantStore(settings.qdrant_url, settings.qdrant_collection, emb.dim, emb.id,
                         settings.qdrant_timeout)
        if st.available():
            store, embedder = st, emb
    return TaxTools(ledger, adapter, store=store, embedder=embedder, retrieval_cfg=settings.retrieval,
                    no_sales=load_declared(settings.db_path.parent / "declared.yaml"))


def redact(result: dict) -> dict:
    """Strip filing text from a tool result; citations name the year's filing, not the user's file."""
    out = strip_filing_text(result)
    if "citations" in out:
        out["citations"] = [{**c, "source_file": f"modelo100_{c['year']}"} for c in out["citations"]]
    return out


def register_tools(mcp: Any, tools: TaxTools, *, filing_text: bool = False) -> Any:
    """Register the tools. Unless `filing_text`, results carry no text read from the filings,
    because the connected agent may be cloud-hosted. Amounts are always returned."""
    lock = threading.RLock()  # one SQLite connection shared across FastMCP worker threads

    def serialized(fn):
        @functools.wraps(fn)
        def inner(*a, **kw):
            with lock:
                result = fn(*a, **kw)
            return result if filing_text else redact(result)

        return inner

    for fn in (tools.get_casilla, tools.find_casillas, tools.compare_casillas, tools.summarize_casillas,
               tools.calculate_effective_tax_rate,
               tools.reconcile_filing, tools.search_filings):
        mcp.tool(name=fn.__name__)(serialized(fn))
    return mcp


def build_server(settings: Settings | None = None):
    from fastmcp import FastMCP

    tools = make_tools(settings or load_settings())  # loads .env before the flag is read
    return register_tools(FastMCP("tax-rag"), tools,
                          filing_text=os.getenv("RAG_TAX_MCP_FILING_TEXT") == "1")


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
