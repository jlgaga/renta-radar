"""Hybrid retrieval: Qdrant dense search + SQLite BM25 lexical search, fused with RRF."""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field

from src.storage.qdrant_store import QdrantStore, SearchFilters
from src.storage.sqlite_db import ChunkRow, Ledger


def _tokens(text: str) -> list[str]:
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9]+", t)


def bm25(query: str, docs: list[ChunkRow], k1: float = 1.5, b: float = 0.75) -> list[tuple[str, float]]:
    q = _tokens(query)
    toks = [_tokens(d.text) for d in docs]
    if not docs or not q:
        return []
    avg = sum(map(len, toks)) / len(toks) or 1.0
    df = {t: sum(1 for d in toks if t in d) for t in set(q)}
    out = []
    for d, tk in zip(docs, toks, strict=True):
        s = 0.0
        for t in set(q):
            tf = tk.count(t)
            if not tf:
                continue
            idf = math.log(1 + (len(docs) - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(tk) / avg))
        if s > 0:
            out.append((d.chunk_id, s))
    return sorted(out, key=lambda x: (-x[1], x[0]))


@dataclass
class SearchOutcome:
    hits: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def hybrid_search(
    ledger: Ledger,
    query: str,
    filters: SearchFilters,
    k: int = 5,
    rrf_k: int = 60,
    store: QdrantStore | None = None,
    embedder=None,
) -> SearchOutcome:
    out = SearchOutcome()
    cands = ledger.chunks(
        year=filters.year, year_min=filters.year_min, year_max=filters.year_max,
        section=filters.section, casilla=filters.casilla,
    )
    by_id = {c.chunk_id: c for c in cands}
    rankings: list[list[str]] = [[cid for cid, _ in bm25(query, cands)]]
    if store is not None and embedder is not None:
        try:
            dense = store.search(embedder.embed([query])[0], filters, max(k * 3, 10))
            rankings.append([cid for cid, _ in dense if cid in by_id])
        except Exception as exc:  # Qdrant down / collection missing -> lexical only
            out.notes.append(f"dense retrieval unavailable ({type(exc).__name__}); lexical only")
    elif store is None:
        out.notes.append("dense retrieval off (Qdrant unreachable or vectors disabled); lexical only")
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (rrf_k + rank)
    for cid, sc in sorted(scores.items(), key=lambda x: (-x[1], x[0]))[:k]:
        c = by_id[cid]
        out.hits.append(
            {
                "score": round(sc, 5), "year": c.tax_year, "source_file": c.source_file,
                "page": c.page, "section": c.section, "casillas": list(c.casillas),
                "snippet": c.text[:300],
            }
        )
    return out
