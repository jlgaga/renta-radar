"""Settings loader. Paths resolve relative to the repo root; env vars override config/app.yaml."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def _abs(p: str | Path) -> Path:
    p = Path(p).expanduser()
    return p if p.is_absolute() else ROOT / p


@dataclass
class Settings:
    root: Path
    raw: dict[str, Any]
    profile: str = "default"  # "default" | "demo"
    db_path: Path = field(init=False)
    raw_pdfs: Path = field(init=False)
    sample_dir: Path = field(init=False)
    outputs: Path = field(init=False)
    aliases_path: Path = field(init=False)
    models_path: Path = field(init=False)
    qdrant_url: str = field(init=False)
    qdrant_collection: str = field(init=False)
    mode: str = field(init=False)

    def __post_init__(self) -> None:
        p = self.raw["paths"]
        env_db = os.getenv("RAG_TAX_DB_PATH")
        self.db_path = _abs(p["demo_db"] if self.profile == "demo" else (env_db or p["db"]))
        self.raw_pdfs = _abs(p["raw_pdfs"])
        self.sample_dir = _abs(p["sample_data"])
        self.outputs = _abs(p["outputs"])
        env_aliases = os.getenv("RAG_TAX_ALIASES_PATH")
        self.aliases_path = _abs(
            p["demo_casilla_aliases"] if self.profile == "demo" else (env_aliases or p["casilla_aliases"])
        )
        self.models_path = _abs(p["models"])
        q = self.raw["qdrant"]
        self.qdrant_url = os.getenv("QDRANT_URL", q["url"])
        suffix = "_demo" if self.profile == "demo" else ""
        self.qdrant_collection = q["collection"] + suffix
        self.mode = os.getenv("RAG_TAX_MODE", self.raw.get("default_mode", "local"))

    @property
    def embeddings(self) -> dict[str, Any]:
        cfg = dict(self.raw["embeddings"])
        cfg["provider"] = os.getenv("RAG_TAX_EMBEDDINGS", cfg["provider"])
        # kept on disk: the library default is a temp dir, which means re-downloading after cleanups
        cfg["cache_dir"] = str(_abs(os.getenv("FASTEMBED_CACHE_PATH") or cfg["cache_dir"]))
        return cfg

    @property
    def retrieval(self) -> dict[str, Any]:
        return self.raw["retrieval"]

    @property
    def ingestion(self) -> dict[str, Any]:
        return self.raw["ingestion"]

    @property
    def qdrant_timeout(self) -> float:
        return float(self.raw["qdrant"].get("timeout_s", 3))

    def load_models(self) -> dict[str, Any]:
        return yaml.safe_load(self.models_path.read_text(encoding="utf-8"))


def charts_demo_db(settings: Settings) -> Path:
    """The demo ledger `make charts DEMO=1` rebuilds: the dashboards and the chat both read it."""
    return settings.db_path.with_name("charts_ledger.db")


def load_declared(path: Path) -> tuple[int, ...]:
    """Years the user says had no sales (`no_sales: [year]`). Their own file, never committed."""
    if not path.exists():
        return ()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return tuple(int(y) for y in raw.get("no_sales", ()))


def load_settings(profile: str = "default", root: Path | None = None) -> Settings:
    root = root or ROOT
    load_dotenv(root / ".env")
    raw = yaml.safe_load((root / "config" / "app.yaml").read_text(encoding="utf-8"))
    return Settings(root=root, raw=raw, profile=profile)
