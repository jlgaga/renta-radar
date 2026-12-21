"""Identifiers stay out of stored headings and file names; local mode stays on the machine."""
import yaml

from src.config import ROOT, load_settings
from src.ingestion.embedder import get_embedder
from src.ingestion.indexer import ingest_paths
from src.storage.qdrant_store import SearchFilters
from src.storage.retrieval import hybrid_search
from src.storage.sqlite_db import Ledger

FILING = "\n".join([
    "MODELO 100 - IRPF", "EJERCICIO 2022 - DECLARACION ORIGINAL", "",
    "AVDA INVENTADA FICTICIA",
    "[0003] Ingresos del trabajo ........................ 1.000,00",
])


def _ingest(tmp_path, adapter, name="a.txt", ledger=None):
    path = tmp_path / name
    path.write_text(FILING, encoding="utf-8")
    ledger = ledger or Ledger(":memory:")
    return ledger, ingest_paths([path], ledger, adapter)


def _sections(ledger, table):
    return {r[0] for r in ledger.conn.execute(f"SELECT section FROM {table}")}


def test_address_heading_is_masked_in_stored_sections(tmp_path, adapter):
    ledger, _ = _ingest(tmp_path, adapter)
    for table in ("chunks", "casilla_values"):
        assert not any("inventada" in s for s in _sections(ledger, table)), table


def test_ingest_repairs_sections_stored_unmasked_and_reindexes_them(tmp_path, adapter):
    ledger, _ = _ingest(tmp_path, adapter)
    ledger.conn.execute("UPDATE chunks SET section='avda_inventada_ficticia', vector_indexed=1")
    ledger.conn.execute("UPDATE casilla_values SET section='avda_inventada_ficticia'")
    _, report = _ingest(tmp_path, adapter, ledger=ledger)
    assert report.sections_masked > 0
    for table in ("chunks", "casilla_values"):
        assert _sections(ledger, table) == {"address_1"}, table
    assert len(ledger.unindexed_chunks()) > 0
    assert _ingest(tmp_path, adapter, ledger=ledger)[1].sections_masked == 0


def test_identifier_in_file_name_is_not_stored(tmp_path, adapter):
    ledger, _ = _ingest(tmp_path, adapter, name="12345678Z_renta_2022.txt")
    for table in ("filings", "chunks"):
        for (name,) in ledger.conn.execute(f"SELECT source_file FROM {table}"):
            assert "12345678Z" not in name and name.endswith(".txt")


def test_lexical_only_note_does_not_claim_qdrant_is_unconfigured(tmp_path, adapter):
    ledger, _ = _ingest(tmp_path, adapter)
    notes = hybrid_search(ledger, "trabajo", SearchFilters()).notes
    assert notes == ["dense retrieval off (Qdrant unreachable or vectors disabled); lexical only"]


def test_embedder_model_cache_is_kept_inside_the_data_dir(monkeypatch):
    seen = {}

    class Fake:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    monkeypatch.setattr("fastembed.TextEmbedding", Fake)
    monkeypatch.delenv("FASTEMBED_CACHE_PATH", raising=False)
    monkeypatch.setenv("RAG_TAX_EMBEDDINGS", "fastembed")
    get_embedder(load_settings().embeddings)
    assert seen["cache_dir"] == str(ROOT / "data" / "model_cache")


def test_qdrant_container_telemetry_is_off():
    compose = yaml.safe_load((ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8"))
    assert "QDRANT__TELEMETRY_DISABLED=true" in compose["services"]["qdrant"]["environment"]
