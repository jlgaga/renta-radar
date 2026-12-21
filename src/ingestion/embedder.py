"""Embedding providers. `fastembed` = local CPU ONNX; `hash` = deterministic offline fallback."""
from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol


class Embedder(Protocol):
    id: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashEmbedder:
    """Feature-hashing bag-of-words. Not semantic, but deterministic, offline and dependency-free."""

    def __init__(self, dim: int = 384):
        self.dim = dim
        self.id = f"hash-{dim}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * self.dim
            for tok in re.findall(r"\w+", t.lower()):
                h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
                v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


class FastEmbedder:
    def __init__(self, model: str, dim: int, batch_size: int = 16, cache_dir: str | None = None):
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model_name=model, cache_dir=cache_dir)
        self.dim = dim
        self.batch_size = batch_size
        self.id = re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self._model.embed(texts, batch_size=self.batch_size)]


def get_embedder(cfg: dict) -> Embedder:
    if cfg["provider"] == "hash":
        return HashEmbedder(cfg["dim"])
    return FastEmbedder(cfg["model"], cfg["dim"], cfg.get("batch_size", 16), cfg.get("cache_dir"))


def embed_batched(embedder: Embedder, texts: list[str], batch_size: int) -> list[list[float]]:
    out: list[list[float]] = []
    for i in range(0, len(texts), batch_size):
        out.extend(embedder.embed(texts[i : i + batch_size]))
    return out
