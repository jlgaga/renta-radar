"""Qdrant dense-vector store with payload filters (year, year range, section, casilla)."""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from src.storage.sqlite_db import ChunkRow

_NS = uuid.UUID("6f1c2f0e-6c1a-4a53-9a43-5a1d7f0c2b11")


@dataclass(frozen=True)
class SearchFilters:
    year: int | None = None
    year_min: int | None = None
    year_max: int | None = None
    section: str | None = None
    casilla: str | None = None


class QdrantStore:
    def __init__(self, url: str, collection: str, dim: int, embedder_id: str, timeout: float = 3):
        from qdrant_client import QdrantClient

        slug = re.sub(r"[^a-z0-9]+", "_", embedder_id.lower()).strip("_")
        self.collection = f"{collection}__{slug}"
        self.dim = dim
        self.client = QdrantClient(url=url, timeout=int(timeout), check_compatibility=False)

    def available(self) -> bool:
        try:
            self.client.get_collections()
            return True
        except Exception:
            return False

    def ensure_collection(self) -> None:
        from qdrant_client.models import Distance, VectorParams

        if not self.client.collection_exists(self.collection):
            self.client.create_collection(
                self.collection, vectors_config=VectorParams(size=self.dim, distance=Distance.COSINE)
            )

    def upsert(self, chunks: list[ChunkRow], vectors: list[list[float]]) -> None:
        from qdrant_client.models import PointStruct

        self.ensure_collection()
        pts = [
            PointStruct(
                id=str(uuid.uuid5(_NS, c.chunk_id)),
                vector=v,
                payload={
                    "chunk_id": c.chunk_id, "year": c.tax_year, "section": c.section,
                    "casillas": list(c.casillas), "page": c.page, "source_file": c.source_file,
                },
            )
            for c, v in zip(chunks, vectors, strict=True)
        ]
        self.client.upsert(self.collection, points=pts)

    def search(self, vector: list[float], f: SearchFilters, k: int) -> list[tuple[str, float]]:
        from qdrant_client.models import FieldCondition, Filter, MatchValue, Range

        must = []
        if f.year is not None:
            must.append(FieldCondition(key="year", match=MatchValue(value=f.year)))
        if f.year_min is not None or f.year_max is not None:
            must.append(FieldCondition(key="year", range=Range(gte=f.year_min, lte=f.year_max)))
        if f.section:
            must.append(FieldCondition(key="section", match=MatchValue(value=f.section)))
        if f.casilla:
            must.append(FieldCondition(key="casillas", match=MatchValue(value=f.casilla)))
        res = self.client.query_points(
            self.collection, query=vector, query_filter=Filter(must=must) if must else None,
            limit=k, with_payload=True,
        )
        return [(p.payload["chunk_id"], float(p.score)) for p in res.points if p.payload]
