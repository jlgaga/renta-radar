"""Modelo 100 (Spain IRPF) adapter: header detection, parsing, year-aware alias resolution."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import yaml

from src.adapters.base import FilingHeader, ParsedFiling, RateSpec, ReconcileRule, Resolution
from src.adapters.modelo_100_es.rules import NET_LOSS_BOXES, NET_LOSS_FALLBACKS, RATES, RULES
from src.ingestion.casilla_parser import scan_casillas
from src.ingestion.pdf_extractor import TextItem
from src.ingestion.positional_parser import scan_positions

_YEAR = re.compile(r"EJERCICIO\s*[:\-]?\s*(20\d{2}|19\d{2})", re.IGNORECASE)
# older AEAT layouts: the cover prints MODELO and 100 on separate lines, without the year
_COVER = (re.compile(r"^[ \t]*MODELO[ \t]*$", re.MULTILINE), re.compile(r"^[ \t]*100[ \t]*$", re.MULTILINE))
# 'Ejercicio 2021' or 'Ejercicio' / '2018' filling whole lines (running text mentions other years)
_YEAR_HEADER = re.compile(r"^[ \t]*ejercicio\s+(20\d{2})[ \t]*$", re.IGNORECASE | re.MULTILINE)
_BARE_YEAR = re.compile(r"20\d{2}")
# up to this tax year the form numbers its boxes with 3 digits
_LAST_3_DIGIT_YEAR = 2016
# up to this tax year the text layer separates amounts from box numbers: match them by position
_LAST_POSITIONAL_YEAR = 2014


def _year_from_page_headers(pages: Sequence[str]) -> int | None:
    """Tax year from page headers; None unless they agree on exactly one year."""
    years = {int(y) for p in pages for y in _YEAR_HEADER.findall(p)}
    if not years:
        # last resort: a bare year line near the top of at least 3 pages (running header)
        seen: Counter[int] = Counter()
        for p in pages:
            top = [ln.strip() for ln in p.splitlines() if ln.strip()][:5]
            seen.update({int(ln) for ln in top if _BARE_YEAR.fullmatch(ln)})
        years = {y for y, n in seen.items() if n >= 3}
    return years.pop() if len(years) == 1 else None


def norm(s: str) -> str:
    t = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[_\-]+", " ", t)).strip()


# words in a question that say nothing about which box is meant (normalised)
_FILLER = frozenset(
    "a all and are box casilla casillas de del did do el en este for from give how i in is la las last los "
    "me mi mis much my of on or para por que cual cuales cuanto fue show since desde tell the to total un una "
    "was were what which y year years ano anos about value amount importe ultimos".split())


def _stem(word: str) -> str:
    return re.sub(r"(es|s)$", "", word) if len(word) > 4 else word


def _active(maps: list[dict[str, Any]], year: int) -> list[str]:
    return [
        m["casilla"]
        for m in maps
        if m["from"] <= year and (m.get("to") is None or year <= m["to"])
    ]


class Modelo100ES:
    name = "modelo_100_es"

    def __init__(self, aliases_path: Path):
        cfg = yaml.safe_load(aliases_path.read_text(encoding="utf-8"))
        self._casillas: dict[str, dict[str, Any]] = cfg["casillas"]
        self._aliases: dict[str, dict[str, Any]] = cfg["aliases"]
        self._remap = bool(cfg.get("remap", True))
        self._reconcile: list[str] = cfg["reconcile"]
        self._labels_dir = aliases_path.parent / cfg["labels"] if cfg.get("labels") else None
        self._names: dict[int, dict[str, str]] = {}
        self._lookup: dict[str, set[str]] = {}
        for key, spec in self._aliases.items():
            for t in [key, *spec.get("terms", [])]:
                self._lookup.setdefault(norm(t), set()).add(key)

    # --- parsing -----------------------------------------------------------------------
    def detect_header(self, first_page_text: str, later_pages: Sequence[str] = ()) -> FilingHeader | None:
        year = None
        if "modelo 100" in first_page_text.lower() and (m := _YEAR.search(first_page_text)):
            year = int(m.group(1))
        elif all(p.search(first_page_text) for p in _COVER):
            year = _year_from_page_headers([first_page_text, *later_pages])
        if year is None:
            return None
        ftype = "complementaria" if "complementaria" in first_page_text.lower() else "original"
        return FilingHeader(tax_year=year, filing_type=ftype)

    def parse(
        self, pages: list[str], positions: Callable[[], list[list[TextItem]]] | None = None
    ) -> ParsedFiling | None:
        header = self.detect_header(pages[0] if pages else "", pages[1:])
        if header is None:
            return None
        records, conflicts = scan_casillas(pages, 3 if header.tax_year <= _LAST_3_DIGIT_YEAR else 4)
        unmatched = 0
        if header.tax_year <= _LAST_POSITIONAL_YEAR and positions and (layout := positions()):
            records, conflicts, unmatched = scan_positions(layout)
        return ParsedFiling(header=header, records=records, pages=pages, conflicts=conflicts, unmatched=unmatched)

    # --- aliases -----------------------------------------------------------------------
    def casilla_label(self, casilla: str) -> str:
        return self._casillas.get(casilla, {}).get("label", "")

    def _year_names(self, year: int) -> dict[str, str]:
        if year not in self._names:
            path = self._labels_dir / f"{year}.tsv" if self._labels_dir else None
            lines = path.read_text(encoding="utf-8").splitlines() if path and path.exists() else []
            self._names[year] = dict(ln.split("\t", 1) for ln in lines)
        return self._names[year]

    def official_name(self, casilla: str, year: int) -> str:
        """AEAT's name for a box in that year ("" if unknown). Box numbers change meaning by year."""
        return self._year_names(year).get(casilla, "")

    def unit(self, casilla: str, year: int) -> str:
        """Average-rate boxes hold percentages; everything else is money."""
        name = norm(self.official_name(casilla, year))
        return "%" if re.search(r"\btipos? medios?\b", name) else "EUR"

    def search_names(self, text: str, year: int) -> list[tuple[str, str]]:
        """Boxes whose official (Spanish) name contains every meaningful word of `text`."""
        wanted = [_stem(w) for w in re.findall(r"[a-z]{3,}", norm(text)) if w not in _FILLER]
        if not wanted:
            return []
        return [(box, name) for box, name in self._year_names(year).items()
                if all(any(w.startswith(t) for w in re.findall(r"[a-z]+", norm(name))) for t in wanted)]

    def alias_terms(self) -> dict[str, set[str]]:
        """normalized term -> alias keys (used by the question planner)."""
        return self._lookup

    def expand(self, alias: str) -> list[str]:
        """A broad alias ("capital gains") stands for several, each answered and cited on its own."""
        return self._aliases.get(alias, {}).get("expand", [alias])

    def alias_casillas(self, alias: str, year: int) -> list[str]:
        return _active(self._aliases[alias]["maps"], year)

    def resolve(self, alias_or_casilla: str, year: int) -> Resolution:
        x = alias_or_casilla.strip()
        if re.fullmatch(r"\d{3,4}", x):
            return Resolution("ok", (x,))
        keys = sorted(self._lookup.get(norm(x), ()))
        if not keys:
            return Resolution("not_found", notes=(f"unknown alias {x!r}",))
        found: list[str] = []
        for k in keys:
            found.extend(c for c in self.alias_casillas(k, year) if c not in found)
        if not found:
            return Resolution("not_found", notes=(f"alias {x!r} has no casilla mapping for {year}",))
        if len(found) > 1:
            return Resolution(
                "ambiguous", tuple(found), (f"alias {x!r} matches casillas {', '.join(found)} in {year}",)
            )
        notes = tuple(self._aliases[k]["note"] for k in keys if "note" in self._aliases[k])
        return Resolution("ok", tuple(found), notes)

    def remap(self, casilla: str, year: int) -> Resolution | None:
        """Casilla drift: a code that an alias maps elsewhere in `year` (e.g. renumbered boxes)."""
        if not self._remap:
            return None
        targets: list[str] = []
        for spec in self._aliases.values():
            if any(m["casilla"] == casilla for m in spec["maps"]):
                targets += [c for c in _active(spec["maps"], year) if c != casilla]
        targets = list(dict.fromkeys(targets))
        if len(targets) == 1:
            return Resolution(
                "ok", tuple(targets), (f"casilla {casilla} is mapped to {targets[0]} in {year}",)
            )
        return None

    # --- reconciliation / rates --------------------------------------------------------
    def reconcile_rules(self) -> list[ReconcileRule]:
        by_name = {r.name: r for r in RULES}
        return [by_name[n] for n in self._reconcile]

    def rate_specs(self) -> list[RateSpec]:
        return list(RATES)

    def net_loss_box(self, alias: str, year: int) -> str | None:
        return NET_LOSS_BOXES.get(alias, {}).get(year)

    def net_loss_fallbacks(self) -> dict[str, tuple[str, str]]:
        return dict(NET_LOSS_FALLBACKS)
