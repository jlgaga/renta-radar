from pathlib import Path

import pytest

from src.adapters import get_adapter
from src.config import ROOT
from src.ingestion.indexer import ingest_paths
from src.mcp_servers.tax_rag_server import TaxTools
from src.storage.sqlite_db import Ledger

SAMPLES = ROOT / "examples" / "sample_data"
ALIASES = ROOT / "config" / "casilla_aliases.demo.yaml"


@pytest.fixture(autouse=True)
def _no_real_api_key(monkeypatch):
    """Tests never call the public LLM: an empty value stops load_dotenv restoring the key from .env."""
    monkeypatch.setenv("GEMINI_API_KEY", "")


@pytest.fixture
def adapter():
    return get_adapter("modelo_100_es", ALIASES)


@pytest.fixture
def ledger(adapter):
    led = Ledger(":memory:")
    ingest_paths([SAMPLES], led, adapter)
    yield led
    led.close()


@pytest.fixture
def tools(ledger, adapter):
    return TaxTools(ledger, adapter)


def make_filing(year: int, values: dict[str, str], *, ftype: str = "ORIGINAL") -> str:
    """Build a tiny synthetic filing text from {casilla: '1.234,56'}."""
    lines = ["MODELO 100 - IRPF", f"EJERCICIO {year} - DECLARACION {ftype}", "", "RENDIMIENTOS"]
    lines += [f"[{c}] Label {c} ........................ {v}" for c, v in values.items()]
    return "\n".join(lines)


@pytest.fixture
def write_filing(tmp_path: Path):
    def _w(name: str, year: int, values: dict[str, str], ftype: str = "ORIGINAL") -> Path:
        p = tmp_path / name
        p.write_text(make_filing(year, values, ftype=ftype), encoding="utf-8")
        return p

    return _w
