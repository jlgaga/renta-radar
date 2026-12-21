"""Masks Spanish personal identifiers before indexing, public fixtures or external LLM calls."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

# Order matters: IBAN before generic account numbers; labelled lines last.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "IBAN",
        re.compile(
            r"\b(?:(?i:ES)\d{2}(?:[ -]?\d{4}){5}"  # Spanish: any case, spaces or hyphens
            r"|[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?)\b"
        ),
    ),
    ("ACCOUNT", re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{2}[ -]\d{10}\b|\b\d{20}\b")),
    ("NIE", re.compile(r"\b[XYZxyz][- ]?\d{7}[- ]?[A-Za-z]\b")),
    # a space before the letter only counts when it is a capital: "12345678 y" is prose
    ("NIF", re.compile(r"\b(?:\d{8}|\d{2}\.\d{3}\.\d{3})(?:-?[A-Za-z]| [A-Z])\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("PHONE", re.compile(r"(?<![\d.,])(?:\+34[ -]?)?[6-9]\d{2}[ -]?\d{3}[ -]?\d{3}(?![\d.,])")),
    (
        "ADDRESS",
        re.compile(
            r"\b(?:Calle|C/|Avda\.?|Avenida|Plaza|Pza\.?|Paseo|Camino|Carrer|Street)\s+[^\n,;]{2,60}"
            r"(?:,?\s*(?:n[ºo°.]?\s*)?\d+[^\n,;]{0,25})?",
            re.IGNORECASE,
        ),
    ),
    (
        "NAME",
        re.compile(
            r"(?i)\b(?:apellidos y nombre|nombre|titular|contribuyente)[ \t]*:[ \t]*"
            r"([A-ZÁÉÍÓÚÑ][^\n]{2,60})"
        ),
    ),
]


@dataclass
class ScrubResult:
    text: str
    counts: dict[str, int] = field(default_factory=dict)
    original_chars: int = 0

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def scrub(text: str) -> ScrubResult:
    """Replace PII with stable placeholders like [NIF_1]; identical values share a placeholder."""
    counts: Counter[str] = Counter()
    seen: dict[tuple[str, str], str] = {}
    out = text
    for label, pattern in _PATTERNS:

        def _sub(m: re.Match[str], label: str = label) -> str:
            g = 1 if m.re.groups else 0  # labelled patterns mask only the captured value
            value = m.group(g).strip()
            key = (label, re.sub(r"\s+", "", value).upper())
            if key not in seen:
                seen[key] = f"[{label}_{sum(1 for k in seen if k[0] == label) + 1}]"
            counts[label] += 1
            start, end = m.span(g)
            base = m.start()
            whole = m.group(0)
            return whole[: start - base] + seen[key] + whole[end - base :]

        out = pattern.sub(_sub, out)
    return ScrubResult(text=out, counts=dict(counts), original_chars=len(text))


# label may be the filing's own box text, section is a slug of its headings, source_file is the user's name
_FREE_TEXT_KEYS = {"snippet", "raw_label", "label", "section", "source_file"}


def strip_filing_text(obj):
    """Drop filing-derived text before it can reach a cloud model: pattern scrubbing cannot
    catch unlabelled names (issuers, relatives, addresses) in real PDFs."""
    if isinstance(obj, dict):
        return {k: strip_filing_text(v) for k, v in obj.items() if k not in _FREE_TEXT_KEYS}
    if isinstance(obj, list):
        return [strip_filing_text(v) for v in obj]
    return obj


def redaction_receipt(
    messages: list[dict[str, str]], destination: str, counts: dict[str, int]
) -> dict:
    """Summary printed on --mode public runs: what was masked and what leaves the machine."""
    return {
        "destination": destination,
        "messages": len(messages),
        "outbound_chars": sum(len(m.get("content", "")) for m in messages),
        "masked_entities": dict(sorted(counts.items())),
        "total_masked": sum(counts.values()),
        "scope": "prompt text only: question + verified ledger facts, amounts included; no files "
        "or raw PDFs; identifiers masked by pattern (names only after a label)",
    }


def format_receipt(receipt: dict, preview: bool = False) -> str:
    masked = ", ".join(f"{k}×{v}" for k, v in receipt["masked_entities"].items()) or "none found"
    title = "REDACTION RECEIPT" + (" (preview — nothing sent)" if preview else "")
    return (
        f"--- {title} ---\n"
        f"destination : {receipt['destination']}\n"
        f"payload     : {receipt['messages']} message(s), {receipt['outbound_chars']} chars\n"
        f"masked      : {masked} (total {receipt['total_masked']})\n"
        f"scope       : {receipt['scope']}\n"
        f"---------------------"
    )
