"""Casilla line parser: '[0003] Label .... 52.340,00' or AEAT 'Label 52.340,00 0003' -> CasillaRecord."""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation

from src.adapters.base import CasillaRecord
from src.ingestion.pii_scrubber import scrub

_AMOUNT = r"\(?-?\d[\d.]*(?:,\d+)?\)?-?"
# strict: bracketed code with dot/space leader before the amount
_STRICT = re.compile(
    rf"^\s*\[(?P<c>\d{{4}})\]\s*(?P<label>.+?)\s*(?:[.·_]{{2,}}|\s{{3,}})\s*(?P<v>{_AMOUNT})\s*€?\s*$"
)
# loose: bare code, single spaces, amount must have decimal comma (avoids matching years)
_LOOSE = re.compile(r"^\s*(?P<c>\d{4})[\s:.-]+(?P<label>\D.*?)\s+(?P<v>-?[\d.]*\d,\d{2})\s*€?\s*$")
# AEAT PDF layout: label, then amount, then the box number at the end of the line
_TRAILING = re.compile(
    r"^(?P<label>.*?)(?:^|\s)(?P<v>-?(?:\d{1,3}(?:\.\d{3})+|\d+),\d{2}-?)\s+(?P<c>\d{4})\s*$"
)
# same layout with the 3-digit box numbers of older forms; only used when the caller asks for it
_TRAILING_3 = re.compile(_TRAILING.pattern.replace(r"\d{4})", r"\d{3})"))
_THOUSANDS = re.compile(r"^\d{1,3}(\.\d{3})+$")


def slugify(text: str) -> str:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")


def section_slug(heading: str) -> str:
    """Slug of a filing heading, identifiers masked: headings can be an address or a name."""
    return slugify(scrub(heading).text)


def mask_section(section: str) -> str:
    """Re-mask an already stored slug (unchanged when it holds no identifier)."""
    res = scrub(section.replace("_", " ").upper())
    return slugify(res.text) if res.total else section


def parse_amount(raw: str) -> Decimal:
    """Parse Spanish-formatted amounts: 1.234,56 | -1.234,56 | (1.234,56) | 1234.56 | 1.234."""
    s = raw.strip().replace("€", "").replace(" ", "")
    neg = s.startswith("-") or s.endswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-()")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif _THOUSANDS.match(s):
        s = s.replace(".", "")
    try:
        d = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError(f"unparseable amount: {raw!r}") from exc
    return -d if neg else d


def _is_heading(line: str) -> bool:
    s = line.strip()
    letters = [ch for ch in s if ch.isalpha()]
    return (
        len(letters) >= 4
        and s == s.upper()
        and not re.search(r"\d{4}", s)
        and not s.startswith(("*", "-", "="))
    )


def scan_casillas(pages: list[str], code_digits: int = 4) -> tuple[list[CasillaRecord], list[str]]:
    """Return (records, conflicting codes). A box repeated with *different* values (e.g. one row per
    asset) is omitted and listed as conflicting: reporting one row would understate the figure."""
    records: dict[str, CasillaRecord] = {}
    conflicts: set[str] = set()
    for page_no, text in enumerate(pages, start=1):
        section = "general"
        for line in text.splitlines():
            if _is_heading(line):
                section = section_slug(line)
                continue
            m = _STRICT.match(line) if code_digits == 4 else None
            confidence = 1.0
            if not m and code_digits == 4:
                m = _LOOSE.match(line)
                confidence = 0.7
                if m and 1990 <= int(m.group("c")) <= 2099:
                    m = None
            if not m:
                m = (_TRAILING if code_digits == 4 else _TRAILING_3).match(line)
                confidence = 0.9
            if not m:
                continue
            code = m.group("c")
            try:
                value = parse_amount(m.group("v"))
            except ValueError:
                continue
            if code in records:
                if records[code].value != value:
                    conflicts.add(code)
                continue
            records[code] = CasillaRecord(
                casilla=code,
                raw_label=m.group("label").strip(" .·_"),
                value=value,
                page=page_no,
                section=section,
                extraction_confidence=confidence,
            )
    return [r for c, r in records.items() if c not in conflicts], sorted(conflicts)


def parse_casillas(pages: list[str]) -> list[CasillaRecord]:
    return scan_casillas(pages)[0]
