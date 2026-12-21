"""The chat page: what it answers and what it refuses."""
import json

import pytest
from starlette.testclient import TestClient

from src.client.web import create_app
from src.config import load_settings

BASE = "http://127.0.0.1:8000"
JSON = {"content-type": "application/json", "origin": BASE}


@pytest.fixture
def client(tools):
    def fake(**kw):
        raise OSError("no model in tests")

    app = create_app(load_settings("demo"), tools, lang="en", completion_fn=fake)
    with TestClient(app, base_url=BASE) as c:
        yield c


def ask(client, question, **body):
    r = client.post("/api/ask", headers=JSON, json={"question": question, "session": "s1", **body})
    return r, [json.loads(line) for line in r.text.splitlines()] if r.status_code == 200 else []


def test_the_page_ticks_the_local_model_and_only_grafana_may_frame_it(client):
    r = client.get("/")
    assert r.status_code == 200 and 'id="local" checked' in r.text
    policy = r.headers["content-security-policy"]
    assert "frame-ancestors http://127.0.0.1:3000 http://localhost:3000" in policy
    assert "default-src 'self'" in policy
    assert client.get("/static/chat.js").status_code == 200
    assert "innerHTML" not in client.get("/static/chat.js").text  # model and filing text stay text


def test_an_answer_comes_with_facts_and_sources_and_local_is_the_default(client):
    r, events = ask(client, "What was my salary in 2022?")
    assert [e["type"] for e in events] == ["answer"]
    assert "52340.00" in events[0]["facts"] and "casilla 0003" in events[0]["sources"]
    assert "local LLM call failed" in events[0]["warning"]


def test_public_mode_sends_the_receipt_first(client):
    _, events = ask(client, "What was my salary in 2022?", local=False)
    assert [e["type"] for e in events] == ["receipt", "answer"]
    assert "REDACTION RECEIPT" in events[0]["text"]


def test_follow_ups_belong_to_their_session(client):
    ask(client, "What was my salary in 2022?")
    _, events = ask(client, "and in 2023?")
    assert "0003" in events[0]["facts"] and "2023" in events[0]["facts"]


@pytest.mark.parametrize("headers,status", [
    ({**JSON, "host": "evil.example:8000"}, 400),
    ({**JSON, "origin": "http://evil.example"}, 403),
    ({"content-type": "application/json"}, 403),
    ({**JSON, "content-type": "text/plain"}, 415),
])
def test_foreign_requests_are_refused(client, headers, status):
    r = client.post("/api/ask", headers=headers, content=b'{"question": "salary 2022"}')
    assert r.status_code == status and "access-control-allow-origin" not in r.headers


@pytest.mark.parametrize("body", [b"{", b"[]", b'{"question": "  "}', b'{"question": 5}',
                                  json.dumps({"question": "a" * 1001}).encode(), b"x" * 20000])
def test_bad_questions_are_refused(client, body):
    assert client.post("/api/ask", headers=JSON, content=body).status_code in (400, 413)


def test_a_failure_does_not_leak_its_message(client, tools, monkeypatch):
    def boom(*a, **k):
        raise ValueError("private detail")

    monkeypatch.setattr(tools, "get_casilla", boom)
    r, events = ask(client, "What was my salary in 2022?")
    assert events[-1]["type"] == "error" and "private detail" not in r.text
