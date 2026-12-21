"""`rag-tax charts` writes the export; `make charts` then refreshes Grafana. Never the real ledger."""
import re
import sqlite3

import pytest

from src.client import cli
from src.config import ROOT, load_settings


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """Both profiles point at temporary paths."""
    def _load(profile="default", root=None):
        s = load_settings(profile)
        s.db_path = tmp_path / f"{profile}.db"
        s.outputs = tmp_path / "outputs"
        s.aliases_path = ROOT / "config" / "casilla_aliases.demo.yaml"
        return s

    monkeypatch.setattr(cli, "load_settings", _load)
    monkeypatch.setenv("QDRANT_URL", "http://127.0.0.1:9")
    return tmp_path / "outputs" / "charts" / "metrics.db"


def test_demo_export_is_marked_synthetic_and_has_runs(isolated, capsys):
    assert cli.main(["charts", "--demo"]) == 0
    conn = sqlite3.connect(isolated)
    assert conn.execute("SELECT dataset FROM meta").fetchone() == ("synthetic",)
    statuses = {r[0] for r in conn.execute("SELECT status FROM runs")}
    assert "eval-pass" in statuses and "ok" in statuses
    conn.close()


def test_charts_before_any_ingest_says_what_to_do(isolated, capsys):
    assert cli.main(["charts"]) == 1
    assert "run `make ingest` first" in capsys.readouterr().out
    assert not isolated.exists()


def test_make_charts_restarts_grafana_after_a_successful_export():
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    recipe = re.search(r"^charts:[^\n]*\n((?:\t[^\n]*\n)+)", text, re.M).group(1)
    steps = ["$(CLI) charts", "up -d --build grafana chat", "restart grafana chat"]
    assert sorted(steps, key=recipe.index) == steps


def test_demo_runs_start_from_an_empty_history(isolated, tmp_path, capsys):
    from src.storage.sqlite_db import Ledger

    old = Ledger(tmp_path / "demo.db")
    old.log_run("public", "earlier-model", 5, 1, "ok")
    old.close()
    assert cli.main(["charts", "--demo"]) == 0
    conn = sqlite3.connect(isolated)
    assert conn.execute("SELECT COUNT(*) FROM runs WHERE model='earlier-model'").fetchone() == (0,)
    conn.close()
    assert Ledger(tmp_path / "demo.db").telemetry()  # the demo ledger itself is left alone
