"""Privacy-safe layout diagnostics for filings the parser rejects.

Output holds only counts, yes/no flags and *masked* line shapes: every word becomes `w`/`W`, amounts
become `<amt>`, long numbers `<num>`, and other digits `9`. No names, identifiers or values.
"""
from __future__ import annotations

import re
from pathlib import Path

from src.adapters.base import DeclarationAdapter
from src.ingestion.casilla_parser import parse_casillas
from src.ingestion.pdf_extractor import extract_pages, extract_positions

_AMT = re.compile(r"-?\(?\d{1,3}(?:\.\d{3})*,\d{2}\)?-?|-?\(?\d+,\d{2}\)?-?")
_TOKEN = re.compile(r"(?P<amt><amt>)|(?P<num>\d{5,})|(?P<dig>\d)|(?P<word>[^\W\d_]+)")
_CODE = re.compile(r"(?<![\d.,])\d{4}(?![\d.,])")


def mask_line(line: str) -> str:
    def sub(m: re.Match[str]) -> str:
        if m["amt"]:
            return "<amt>"
        if m["num"]:
            return "<num>"
        if m["dig"]:
            return "9"
        return "W" if m["word"].isupper() else "w"

    return _TOKEN.sub(sub, _AMT.sub("<amt>", line))


def inspect_file(path: Path, adapter: DeclarationAdapter, max_lines: int = 40) -> list[str]:
    pages = extract_pages(path)
    chars = [len(p.strip()) for p in pages]
    lines = [(n, ln.rstrip()) for n, p in enumerate(pages, 1) for ln in p.splitlines() if ln.strip()]
    candidates = [(n, ln) for n, ln in lines if _AMT.search(ln) or _CODE.search(ln)]

    def pages_with(pattern: str) -> list[int]:
        return [n for n, p in enumerate(pages, 1) if re.search(pattern, p, re.IGNORECASE)][:5]

    def found(pattern: str) -> object:
        return pages_with(pattern) or "none"

    header = "yes" if adapter.detect_header(pages[0] if pages else "", pages[1:]) else "no"
    model = found(r"modelo\s*100")
    apart = found(r"(?s)modelo.{0,80}\b100\b")
    year = found(r"ejercicio\s*[:\-]?\s*20\d\d")
    word = found("ejercicio")
    parsed = adapter.parse(pages, lambda: extract_positions(path))
    extracted = len(parsed.records if parsed else parse_casillas(pages))
    amounts = sum(bool(_AMT.search(x)) for _, x in lines)
    codes = sum(bool(_CODE.search(x)) for _, x in lines)
    out = [
        f"pages: {len(pages)} | pages without text: {chars.count(0)} | total chars: {sum(chars)}",
        f"header accepted: {header}",
        f"pages mentioning 'modelo 100': {model}",
        f"pages mentioning 'modelo' and '100' apart: {apart}",
        f"pages with 'ejercicio' followed by a year: {year}",
        f"pages with the word 'ejercicio': {word}",
        f"casillas the parser extracts: {extracted}",
        f"lines: {len(lines)} | with an amount: {amounts} | with a 4-digit token: {codes}",
    ]
    if not sum(chars):
        out.append("no extractable text: probably a scanned/image PDF (OCR is not supported)")
        return out
    # sample evenly across the document so later pages (liquidation) are represented
    step = max(1, len(candidates) // max_lines)
    out.append("masked line shapes (page: shape):")
    out += [f"  {n:>3}: {mask_line(ln)[:140]}" for n, ln in candidates[::step][:max_lines]]
    return out
