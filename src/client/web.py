"""The chat as a web page, for the Ask panel in Grafana.

It reads the ledger and may call a public model, and any page open in the same browser can reach a
port on this machine. So it answers only its own page, only JSON, one question at a time.

    uv run python -m src.client.web
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from src.client import service
from src.config import Settings, charts_demo_db, load_settings

STATIC = Path(__file__).with_name("static")
PORT = 8000
MAX_QUESTION = 1000
MAX_BODY = 16_000
MAX_SESSIONS = 100
GRAFANA = "http://127.0.0.1:3000 http://localhost:3000"
HEADERS = {
    "Content-Security-Policy": f"default-src 'self'; frame-ancestors {GRAFANA}; base-uri 'none'; "
                               "form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def _refuse(status: int, why: str) -> Response:
    return JSONResponse({"error": why}, status_code=status, headers=HEADERS)


def create_app(settings: Settings, tools, *, lang: str = "en",
               completion_fn: Callable[..., Any] | None = None) -> Starlette:
    page = (STATIC / "chat.html").read_text(encoding="utf-8").replace("{lang}", "es" if lang == "es" else "en")
    sessions: dict[str, Any] = {}  # session id -> last plan, for follow-up questions
    lock = threading.Lock()  # one ledger connection, one local model

    def events(question: str, mode: str, session: str) -> Iterator[str]:
        line = lambda event: json.dumps(event, ensure_ascii=False) + "\n"  # noqa: E731
        t0 = time.perf_counter()
        try:
            with lock:
                d = service.draft(question, tools, settings, mode, sessions.get(session), completion_fn=completion_fn)
                if len(sessions) >= MAX_SESSIONS and session not in sessions:
                    sessions.pop(next(iter(sessions)))
                sessions[session] = d.plan
            if d.receipt:  # shown before anything is sent
                yield line({"type": "receipt", "text": d.receipt})
            with lock:
                reply = service.complete(d)
                tools.ledger.log_run(mode, reply.model, int((time.perf_counter() - t0) * 1000), len(d.calls),
                                     d.status)
            yield line({"type": "answer", "status": d.status, "text": reply.text, "warning": reply.warning,
                        "facts": d.facts_md, "sources": d.sources_md})
        except Exception as exc:  # message omitted: it could quote filing content
            yield line({"type": "error", "text": type(exc).__name__})

    async def index(_: Request) -> Response:
        return HTMLResponse(page, headers=HEADERS)

    async def ask(request: Request) -> Response:
        if request.headers.get("origin") != f"http://{request.headers.get('host')}":
            return _refuse(403, "foreign origin")
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return _refuse(415, "expected application/json")
        raw = bytearray()
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > MAX_BODY:
                return _refuse(413, "too large")
        try:
            body = json.loads(raw)
            question = body["question"].strip()
            session = str(body.get("session", ""))[:64]
        except (ValueError, TypeError, KeyError, AttributeError):
            return _refuse(400, "expected a question")
        if not question or len(question) > MAX_QUESTION:
            return _refuse(400, f"a question of 1 to {MAX_QUESTION} characters")
        mode = "public" if body.get("local") is False else "local"  # only an explicit no sends data out
        stream = events(question, mode, session)
        first = await run_in_threadpool(next, stream)

        def rest() -> Iterator[str]:
            yield first
            yield from stream

        return StreamingResponse(rest(), media_type="application/x-ndjson", headers=HEADERS)

    return Starlette(
        routes=[Route("/", index), Route("/api/ask", ask, methods=["POST"]),
                Mount("/static", StaticFiles(directory=STATIC))],
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])])


def chat_settings(profile: str) -> Settings:
    """Settings for the data the dashboards show."""
    settings = load_settings(profile)
    if profile == "demo":
        settings.db_path = charts_demo_db(settings)
    return settings


def main() -> None:
    import uvicorn

    from src.mcp_servers.tax_rag_server import make_tools

    settings = chat_settings(os.getenv("RAG_TAX_CHAT_PROFILE", "default"))
    app = create_app(settings, make_tools(settings), lang=os.getenv("RAG_TAX_CHAT_LANG", "en"))
    # 0.0.0.0 is inside the container; compose publishes the port on 127.0.0.1 only
    uvicorn.run(app, host=os.getenv("RAG_TAX_CHAT_HOST", "127.0.0.1"), port=PORT, access_log=False)


if __name__ == "__main__":
    main()
