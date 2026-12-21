"""Build config/casilla_labels/<year>.tsv (box number -> official name) from AEAT's published files.

Download the files into one folder (sources: config/README.md), then run:
    uv run --with xlrd python scripts/build_casilla_labels.py <folder>
2012-2014: DR100_<year>.pdf · 2015-2019: DR100_<year>.xls · 2020-2025: diccionarioXSD_<year>.properties
"""
from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "config" / "casilla_labels"
# the box number closing a layout description: "(019)", "(0022)", "(0558]"
_TRAILING_BOX = re.compile(r"[\(\[]\s*(\d{3,4})\s*[\)\]]\s*$")
_FORMULA = re.compile(r"\((?:suma de|[^()]*\[\d{3,4}\])[^()]*(?:\([^()]*\))?[^()]*\)?", re.IGNORECASE)
_PDF_ROW = re.compile(r"^\s*\d+\s+\d+\s+\d+\s+(?:Num|An|A|N|X|Tit)\b\s*(.*)$")


def _clean(name: str) -> str:
    name = _FORMULA.sub("", name).replace("(*)", "")
    return " ".join(name.split()).strip(" -:.")


def _from_description(text: str) -> tuple[str, str] | None:
    text = " ".join(text.split())
    m = _TRAILING_BOX.search(text)
    if not m:
        return None
    name = re.sub(r"^(?:C\s+)?(?:\([A-Z0-9]{1,3}\)\s*)?", "", text[: m.start()].strip())
    return m.group(1), _clean(name)


def _property_name(description: str) -> str:
    name = _clean(description)
    if name.startswith("Tipos medios de gravamen"):  # only the formula says which base: keep that
        base = "del ahorro" if "[0510]" in description else "general"
        name = f"Tipos medios de gravamen, base {base}: {name.split(':')[-1].strip()}"
    return name


def from_properties(path: Path) -> Iterator[tuple[str, str]]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    for line in text.splitlines():
        # [path][type][box][description]: split only 3 times, descriptions hold (unbalanced) brackets
        fields = line.partition("=")[2].strip()[1:-1].split("][", 3)
        if len(fields) >= 4 and re.fullmatch(r"\d{4}", fields[2]):
            yield fields[2], _property_name(fields[3])


def from_xls(path: Path) -> Iterator[tuple[str, str]]:
    import xlrd

    for sheet in xlrd.open_workbook(str(path)).sheets():
        column = None  # where this sheet keeps descriptions; it differs between sheets
        for r in range(sheet.nrows):
            row = sheet.row_values(r)
            heads = [str(c).strip().lower() for c in row]
            if "descripción" in heads:
                column = heads.index("descripción")
            elif column is not None and isinstance(row[0], float) and (
                    hit := _from_description(str(row[column]))):
                yield hit


def from_pdf(path: Path) -> Iterator[tuple[str, str]]:
    from pypdf import PdfReader

    for page in PdfReader(str(path)).pages:
        buf = ""
        for line in (page.extract_text() or "").splitlines():
            if row := _PDF_ROW.match(line):
                buf = row.group(1)
            elif buf:
                buf += " " + line.strip()  # wrapped description
            if buf and (hit := _from_description(buf)):
                yield hit
                buf = ""


def names_for(path: Path) -> dict[str, str]:
    reader = {".properties": from_properties, ".xls": from_xls, ".pdf": from_pdf}[path.suffix]
    found: dict[str, dict[str, str]] = {}
    for box, name in reader(path):
        if name:  # the same box can repeat per property/activity: keep distinct wordings only
            found.setdefault(box, {}).setdefault(re.sub(r"\d+", "", name.lower()), name)
    return {box: " / ".join(list(v.values())[:2])[:240] for box, v in found.items()}


def main(folder: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for year in range(2012, 2026):
        pattern = (f"DR100_{year}.pdf" if year <= 2014 else
                   f"DR100_{year}.xls" if year <= 2019 else f"diccionarioXSD_{year}.properties")
        source = Path(folder) / pattern
        if not source.exists():
            print(f"{year}: {pattern} not found, skipped")
            continue
        names = names_for(source)
        (OUT / f"{year}.tsv").write_text(
            "".join(f"{b}\t{n}\n" for b, n in sorted(names.items())), encoding="utf-8")
        print(f"{year}: {len(names)} boxes")


if __name__ == "__main__":
    main(sys.argv[1])
