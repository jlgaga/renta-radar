import json

import pytest

from src.adapters import get_adapter
from src.client import cli
from src.client.cli import answer, llm_payload, main, strip_filing_text
from src.client.planner import plan, run_plan
from src.config import ROOT, load_settings
from src.ingestion.indexer import ingest_paths
from src.mcp_servers.tax_rag_server import TaxTools
from src.routing.llm_router import LLMResult, LLMRouter
from src.storage.sqlite_db import Ledger


def test_planner_intents(adapter):
    ys = [2021, 2022, 2023]
    assert plan("What was my salary in 2022?", adapter, ys).intent == "get"
    p = plan("compare interest and bonds 2021-2023", adapter, ys)
    assert p.intent == "compare" and p.years == [2021, 2022, 2023] and p.queries == ["cd_interest", "bond_income"]
    assert plan("effective tax rate 2023", adapter, ys).intent == "rate"
    assert plan("reconcile 2022", adapter, ys).intent == "reconcile"
    assert plan("how did my salary change", adapter, ys).years == ys
    assert plan("what about 0338 in 2022", adapter, ys).queries == ["0338"]
    assert plan("cuota liquida 2022", adapter, ys).queries == ["cuota_liquida"]  # not ambiguous 'cuota'
    assert plan("anything about mortgages", adapter, ys).intent == "search"


def test_planner_follow_up_keeps_context(adapter):
    first = plan("salary in 2022", adapter, [2021, 2022, 2023])
    nxt = plan("and in 2023?", adapter, [2021, 2022, 2023], prior=first)
    assert nxt.queries == ["work_income_gross"] and nxt.years == [2023]


def test_golden_eval_passes(capsys):
    assert main(["eval"]) == 0
    assert "golden queries passed" in capsys.readouterr().out


def test_demo_says_how_to_fill_the_dashboards(tmp_path, monkeypatch, capsys):
    s = load_settings("demo")
    s.db_path = tmp_path / "demo.db"
    monkeypatch.setattr(cli, "load_settings", lambda *a: s)
    assert cli.main(["demo"]) == 0
    out = capsys.readouterr().out
    assert "make charts DEMO=1" in out and "./renta-radar.sh charts --demo" in out


def test_eval_file_is_valid_json_with_abstention_cases():
    cases = json.loads((ROOT / "tests" / "eval_queries.json").read_text())
    assert len(cases) >= 10 and len({c["id"] for c in cases}) == len(cases)
    assert any(c["expect"]["status"] == "not_found" for c in cases)


def test_ingest_ask_roundtrip_offline_and_public_receipt(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RAG_TAX_DB_PATH", str(tmp_path / "l.db"))
    monkeypatch.setenv("RAG_TAX_ALIASES_PATH", "config/casilla_aliases.demo.yaml")
    monkeypatch.setenv("QDRANT_URL", "http://127.0.0.1:9")  # unreachable -> graceful degradation
    monkeypatch.setenv("RAG_TAX_EMBEDDINGS", "hash")
    assert main(["ingest", str(ROOT / "examples" / "sample_data")]) == 0
    out = capsys.readouterr().out
    assert "ingested: 6" in out and "Qdrant unreachable" in out
    assert main(["ask", "interest 2022", "--no-llm", "--mode", "public", "--csv", "t.csv"]) == 0
    out = capsys.readouterr().out
    assert "1215.00" in out and "Sources:" in out and "REDACTION RECEIPT (preview" in out
    csv_out = load_settings().outputs / "t.csv"
    assert "1215.00" in csv_out.read_text()
    csv_out.unlink()
    assert main(["ingest", str(ROOT / "examples" / "sample_data"), "--dry-run"]) == 0
    assert "skipped (unchanged): 6" in capsys.readouterr().out


def test_public_mode_without_key_falls_back_to_facts(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RAG_TAX_DB_PATH", str(tmp_path / "l.db"))
    monkeypatch.setenv("RAG_TAX_ALIASES_PATH", "config/casilla_aliases.demo.yaml")
    monkeypatch.setenv("QDRANT_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("RAG_TAX_EMBEDDINGS", "hash")
    main(["ingest", str(ROOT / "examples" / "sample_data")])
    capsys.readouterr()
    assert main(["ask", "salary 2022", "--mode", "public"]) == 0
    out = capsys.readouterr().out
    assert "REDACTION RECEIPT" in out and "GEMINI_API_KEY" in out and "52340.00" in out


def test_public_payload_drops_verbatim_filing_text():
    payload = [{"result": {"hits": [{"snippet": "x", "page": 1}], "citations": [{"raw_label": "y", "year": 2022}]}}]
    assert strip_filing_text(payload) == [{"result": {"hits": [{"page": 1}], "citations": [{"year": 2022}]}}]


def test_llm_payload_drops_citations_but_keeps_year_casilla_and_value(tools, adapter):
    calls = run_plan(plan("compare salary 2021-2023", adapter, tools.ledger.years()), tools)
    payload = llm_payload(calls)
    result = payload[0]["result"]
    assert "citations" not in result
    point = result["series"][0]["points"][1]
    assert (point["year"], point["casilla"], point["value"]) == (2022, "0003", "52340.00")
    assert calls[0].result["citations"]  # the originals still feed the Sources list


def test_answer_sends_no_citations_to_llm_but_prints_sources(tools, monkeypatch, capsys):
    sent = {}

    def fake_complete(self, prep):
        sent["prompt"] = prep.messages[-1]["content"]
        return LLMResult("ok", "fake", 1)

    monkeypatch.setattr(LLMRouter, "complete", fake_complete)
    answer("salary 2022", tools, load_settings("demo"), "local", False)
    assert "52340.00" in sent["prompt"] and "citations" not in sent["prompt"]
    assert "Sources:" in capsys.readouterr().out


@pytest.mark.parametrize("question", ["salary 2022", "anything about retribuciones 2022"])
def test_public_prompt_carries_no_text_read_from_the_filing(question, tmp_path, monkeypatch):
    """Labels, headings and file names come from the user's PDF and may hold unlabelled names."""
    filing = tmp_path / "Inventada_Persona_2022.txt"
    filing.write_text(
        "MODELO 100 - IRPF\nEJERCICIO 2022 - DECLARACION ORIGINAL\n\n"
        "ZUTANITA FICTICIA\n"
        "[0012] Retribuciones de Empresa Imaginaria ........................ 1.000,00\n",
        encoding="utf-8",
    )
    real = get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml")  # no label catalogue
    led = Ledger(":memory:")
    ingest_paths([filing], led, real)
    sent = {}

    def fake_complete(self, prep):
        sent["prompt"] = prep.messages[-1]["content"]
        return LLMResult("ok", "fake", 1)

    monkeypatch.setattr(LLMRouter, "complete", fake_complete)
    _, status = answer(question, TaxTools(led, real), load_settings(), "public", False)
    led.close()
    assert status == "ok"
    for text in ("zutanita", "imaginaria", "inventada"):
        assert text not in sent["prompt"].lower()
