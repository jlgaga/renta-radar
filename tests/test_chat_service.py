"""One answering path for the terminal and the web page."""
from types import SimpleNamespace

from src.client import service
from src.config import load_settings

SETTINGS = load_settings("demo")


def test_a_draft_holds_the_facts_and_sources_the_terminal_prints(tools):
    d = service.draft("What was my salary in 2022?", tools, SETTINGS, "local")
    assert d.status == "ok" and "52340.00" in d.facts_md and "casilla 0003" in d.sources_md
    assert d.receipt is None and d.prep is not None


def test_public_drafts_carry_a_receipt_and_masked_text(tools):
    d = service.draft("What was my salary in 2022? NIF 12345678Z", tools, SETTINGS, "public")
    sent = d.prep.messages[-1]["content"]
    assert "12345678Z" not in sent and "[NIF_1]" in sent and "REDACTION RECEIPT" in d.receipt


def test_completing_uses_the_model_and_falls_back_to_the_facts(tools, monkeypatch):
    d = service.draft("What was my salary in 2022?", tools, SETTINGS, "local")
    reply = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Said."))])
    monkeypatch.setattr(d.router, "_completion", lambda **kw: reply)
    out = service.complete(d)
    assert (out.text, out.warning) == ("Said.", None) and out.model != "none"

    def boom(**kw):
        raise OSError("down")

    monkeypatch.setattr(d.router, "_completion", boom)
    out = service.complete(d)
    assert out.text is None and "OSError" in out.warning and out.model == "none"


def test_local_multi_year_answers_are_written_by_python_not_a_model(tools):
    d = service.draft("Compare CD interest from 2021 to 2023", tools, SETTINGS, "local")
    assert d.summary and d.prep is None
    assert service.complete(d).text == d.summary


def test_a_follow_up_keeps_the_subject(tools):
    first = service.draft("What was my salary in 2022?", tools, SETTINGS, "local")
    then = service.draft("and in 2023?", tools, SETTINGS, "local", prior=first.plan)
    assert then.plan.queries == first.plan.queries and then.plan.years == [2023]
