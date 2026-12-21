import types

import pytest
import yaml

from src.config import ROOT
from src.routing.llm_router import LLMRouter, RouterError

CFG = yaml.safe_load((ROOT / "config" / "models.yaml").read_text())
MSG = [{"role": "user", "content": "Mi NIF es 12345678Z e IBAN ES91 2100 0418 4502 0005 1332"}]


def test_local_mode_sends_as_is_without_receipt():
    prep = LLMRouter("local", CFG).prepare(MSG)
    assert prep.receipt is None and prep.messages == MSG and prep.alias == "local-fast"


def test_public_mode_redacts_and_returns_receipt():
    prep = LLMRouter("public", CFG).prepare(MSG)
    body = prep.messages[0]["content"]
    assert "12345678Z" not in body and "ES91" not in body
    assert prep.receipt["masked_entities"] == {"IBAN": 1, "NIF": 1}
    assert prep.alias == "public-free" and prep.receipt["total_masked"] == 2


def test_invalid_mode_and_missing_key(monkeypatch):
    with pytest.raises(RouterError):
        LLMRouter("cloud", CFG)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    r = LLMRouter("public", CFG, completion_fn=lambda **k: None)
    with pytest.raises(RouterError, match="GEMINI_API_KEY"):
        r.complete(r.prepare(MSG))


def test_complete_uses_injected_fn_and_reports_latency(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen = {}

    def fake(**kw):
        seen.update(kw)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="hi"))])

    r = LLMRouter("public", CFG, completion_fn=fake)
    res = r.complete(r.prepare(MSG))
    assert res.text == "hi" and res.latency_ms >= 0
    assert "12345678Z" not in str(seen["messages"]) and seen["api_key"] == "test-key"


def test_local_uses_api_base_and_wraps_errors(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_BASE", "http://ollama.test:1")
    seen = {}

    def boom(**kw):
        seen.update(kw)
        raise ConnectionError("down")

    r = LLMRouter("local", CFG, completion_fn=boom)
    with pytest.raises(RouterError, match="local LLM call failed"):
        r.complete(r.prepare(MSG))
    assert seen["api_base"] == "http://ollama.test:1"


def _reply(text="hi"):
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=text))])


def test_local_sends_configured_context_size():
    seen = {}

    def fake(**kw):
        seen.update(kw)
        return _reply()

    r = LLMRouter("local", CFG, completion_fn=fake)
    r.complete(r.prepare(MSG))
    assert seen["num_ctx"] == 8192


def test_prompt_too_large_for_context_is_refused_before_sending():
    calls = []
    r = LLMRouter("local", CFG, completion_fn=lambda **k: calls.append(k) or _reply())
    big = [{"role": "user", "content": "1" * 20_000}]
    with pytest.raises(RouterError, match="too large"):
        r.complete(r.prepare(big))
    assert calls == []


def test_no_size_limit_without_configured_context(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    r = LLMRouter("public", CFG, completion_fn=lambda **k: _reply())
    assert r.complete(r.prepare([{"role": "user", "content": "a " * 10_000}])).text == "hi"


def test_temperature_is_sent_only_when_the_alias_sets_it(monkeypatch):
    # Gemini 3.x rejects the parameter; the local model should stay deterministic
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen: dict[str, dict] = {}
    reply = types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="hi"))])
    for mode in ("public", "local"):
        r = LLMRouter(mode, CFG, completion_fn=lambda mode=mode, **kw: seen.update({mode: kw}) or reply)
        r.complete(r.prepare(MSG))
    assert "temperature" not in seen["public"] and seen["local"]["temperature"] == 0
