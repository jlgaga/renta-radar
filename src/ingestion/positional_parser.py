"""Casillas matched by page position, for forms whose text layer separates amounts from box numbers
(Modelo 100 up to 2014): the printed 3-digit box sits just left of the filled-in amount."""
from __future__ import annotations

import re
from collections import Counter

from src.adapters.base import CasillaRecord
from src.ingestion.casilla_parser import parse_amount
from src.ingestion.pdf_extractor import TextItem
from src.ingestion.pii_scrubber import scrub

_AMOUNT = re.compile(r"-?(?:\d{1,3}(?:\.\d{3})*|\d+),\d{2}-?")
_BOX = re.compile(r"\d{3}")
_FUSED = re.compile(r"(\d{3})([A-ZÁÉÍÓÚÑ][a-záéíóúñ].*)", re.DOTALL)  # box number and label in one run
_FIRST_PAGE = 3  # earlier pages are cover and instructions
# window in PDF units: distance from the box origin to the amount origin, and baseline difference
_MIN_DX, _MAX_DX = 15.0, 80.0
_MIN_DY, _MAX_DY = -4.5, 1.0
CONFIDENCE = 0.6
UNNAMED = "matched by page position"
_SAME_LINE = 2.5
_LINE_GAP = 14.0  # largest distance between the lines of one wrapped name
_MAX_EXTRA_LINES = 3
_MAX_NAME = 200
_LEADERS = re.compile(r"(?:[.…·_]\s*){2,}|…")


def _fits(box: TextItem, amount: TextItem) -> bool:
    return (
        box.font != amount.font  # filled-in values use a different font from the printed form
        and _MIN_DX <= amount.x - box.x <= _MAX_DX
        and _MIN_DY <= amount.y - box.y <= _MAX_DY
    )


def _clean(items: list[TextItem]) -> str:
    text = " ".join(i.text for i in sorted(items, key=lambda i: i.x))
    return re.sub(r"\s+", " ", _LEADERS.sub(" ", text)).strip(" .:-")


def _starts_a_name(text: str) -> bool:
    first = next((ch for ch in text if ch.isalpha()), "")
    return first.isupper()


def box_name(box: TextItem, boxes: list[TextItem], printed: list[TextItem]) -> str:
    """Printed wording that leads up to a box, from the form's own text only. Empty when unclear."""
    row = [b for b in boxes if abs(b.y - box.y) <= _SAME_LINE]
    # in a row of columns for the same box, the name sits before the first column
    if len(row) > 1 and len({b.text for b in row}) == 1:
        box = min(row, key=lambda b: b.x)
    left = max((b.x for b in row if b.x < box.x - 1), default=float("-inf"))

    def line(y: float) -> list[TextItem]:
        return [i for i in printed if left < i.x < box.x - 1 and abs(i.y - y) <= _SAME_LINE]

    y = box.y
    name = _clean(line(y))
    for _ in range(_MAX_EXTRA_LINES):
        if _starts_a_name(name):
            break
        above = [i.y for i in printed if left < i.x < box.x - 1 and _SAME_LINE < i.y - y <= _LINE_GAP]
        if not above:
            break
        y = min(above)
        if any(abs(b.y - y) <= _SAME_LINE and b.x > left for b in boxes):
            break  # that line belongs to another box
        name = f"{_clean(line(y))} {name}".strip()
    if not _starts_a_name(name) or sum(ch.isalpha() for ch in name) < 4:
        return ""
    if len(name) > _MAX_NAME:  # keep the end: it is the part next to the box
        name = "… " + name[-_MAX_NAME:].split(" ", 1)[-1]
    return scrub(name).text


def _split_fused(items: list[TextItem]) -> tuple[list[TextItem], dict[tuple, str]]:
    """Separate a box number drawn in the same run as its label; the label is returned by box."""
    out: list[TextItem] = []
    labels: dict[tuple, str] = {}
    for item in items:
        fused = _FUSED.fullmatch(item.text)
        if fused:
            code = fused[1]
            labels[(code, round(item.x), round(item.y), item.font)] = scrub(_clean(
                [TextItem(item.x, item.y, fused[2], item.font)])).text
            item = TextItem(item.x, item.y, code, item.font)
        out.append(item)
    return out, labels


def scan_positions(pages: list[list[TextItem]]) -> tuple[list[CasillaRecord], list[str], int]:
    """Return (records, conflicting codes, unmatched amounts). An amount is kept only when exactly one
    box fits it and no other amount claims that same printed box; anything else is left out."""
    records: dict[str, CasillaRecord] = {}
    conflicts: set[str] = set()
    unmatched = 0
    # any font used for an amount holds filled-in data: never take names from it
    filled = {i.font for page in pages[_FIRST_PAGE - 1:] for i in page
              if _AMOUNT.fullmatch(i.text) and any(
                  _BOX.fullmatch(b.text) and _fits(b, i) for b in page)}
    for page_no, items in enumerate(pages, start=1):
        if page_no < _FIRST_PAGE:
            continue
        items, labels = _split_fused(items)
        # a set: bold text is sometimes drawn twice at the same spot
        boxes = {(i.text, round(i.x), round(i.y), i.font): i for i in items if _BOX.fullmatch(i.text)}
        amounts = [i for i in items if _AMOUNT.fullmatch(i.text)]
        matches = [[k for k, b in boxes.items() if _fits(b, a)] for a in amounts]
        claims = Counter(m[0] for m in matches if len(m) == 1)
        for amount, found in zip(amounts, matches, strict=True):
            if len(found) != 1 or claims[found[0]] != 1:
                # filled-in figures only: printed amounts in running text have no box and are not counted
                unmatched += any(b.font != amount.font for b in boxes.values())
                continue
            code = found[0][0]
            value = parse_amount(amount.text)
            if code in records:
                if records[code].value != value:
                    conflicts.add(code)
                continue
            printed = [i for i in items if i.font not in filled and not _BOX.fullmatch(i.text)
                       and not _AMOUNT.fullmatch(i.text)]
            name = labels.get(found[0]) or box_name(boxes[found[0]], list(boxes.values()), printed)
            records[code] = CasillaRecord(
                casilla=code, raw_label=name or UNNAMED, value=value, page=page_no,
                section="general", extraction_confidence=CONFIDENCE,
            )
    return [r for c, r in records.items() if c not in conflicts], sorted(conflicts), unmatched
