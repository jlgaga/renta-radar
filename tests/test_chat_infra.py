"""The chat container stays on this machine, carries no data or secrets, and follows the dashboards."""
import yaml

from src.client.web import chat_settings
from src.config import ROOT, charts_demo_db, load_settings
from src.viz.catalogue import load_charts
from src.viz.dashboards import build_dashboards

COMPOSE = yaml.safe_load((ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
MAKEFILE = (ROOT / "Makefile").read_text(encoding="utf-8")


def test_chat_is_published_locally_and_runs_as_the_user():
    chat = COMPOSE["chat"]
    assert chat["ports"] == ["127.0.0.1:8000:8000"] and "profiles" not in chat and chat["mem_limit"]
    assert chat["user"] == "${CHAT_UID:-1000}:${CHAT_GID:-1000}"
    assert set(chat["volumes"]) == {"../data:/app/data", "../config:/app/config:ro"}


def test_the_key_is_passed_at_run_time_only():
    assert "GEMINI_API_KEY=${GEMINI_API_KEY-}" in COMPOSE["chat"]["environment"]
    assert "args" not in COMPOSE["chat"]["build"]
    dockerfile = (ROOT / "docker" / "app" / "Dockerfile").read_text(encoding="utf-8")
    assert "GEMINI" not in dockerfile and "COPY . " not in dockerfile and "data" not in dockerfile
    ignore = [ln for ln in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
              if ln and not ln.startswith("#")]
    assert ignore[0] == "*"  # nothing reaches the build unless listed
    assert {ln for ln in ignore if ln.startswith("!")} == {"!pyproject.toml", "!uv.lock", "!src"}


def test_grafana_allows_the_frame_and_both_start_together():
    assert "GF_PANELS_DISABLE_SANITIZE_HTML=true" in COMPOSE["grafana"]["environment"]
    assert "up -d --build grafana chat" in MAKEFILE and "up -d --build qdrant grafana chat" in MAKEFILE


def test_the_chat_follows_the_data_and_language_of_the_dashboards():
    env = set(COMPOSE["chat"]["environment"])
    assert {"RAG_TAX_CHAT_PROFILE=${CHAT_PROFILE-default}", "RAG_TAX_CHAT_LANG=${CHAT_LANG-en}"} <= env
    assert "outputs/charts/profile" in MAKEFILE and "export CHAT_PROFILE" in MAKEFILE


def test_the_ask_page_frames_the_chat_in_both_languages():
    for lang, title, hint in (("en", "Ask", "make charts"), ("es", "Preguntar", "make charts")):
        d = build_dashboards(load_charts(), lang)["ask"]
        assert d["title"] == title
        html = next(p for p in d["panels"] if p["type"] == "text")["options"]["content"]
        assert f'src="http://127.0.0.1:8000/?lang={lang}"' in html and hint in html


def test_the_demo_chat_reads_the_ledger_the_demo_dashboards_were_drawn_from():
    assert chat_settings("demo").db_path == charts_demo_db(load_settings("demo"))
    assert chat_settings("demo").db_path.name == "charts_ledger.db"
    assert chat_settings("default").db_path == load_settings().db_path
