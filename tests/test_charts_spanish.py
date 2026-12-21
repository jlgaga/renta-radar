"""The dashboards in Spanish, and the tooltips that explain each figure."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from src.adapters import get_adapter
from src.config import ROOT
from src.viz.catalogue import load_charts
from src.viz.dashboards import build_dashboards, render
from src.viz.export import _meaning, export_metrics
from tests.test_charts_dashboards import panels, queries, substitute

CHARTS = load_charts()
ES = build_dashboards(CHARTS, "es")
EN = build_dashboards(CHARTS, "en")


def _db(tools, tmp_path, lang):
    out = tmp_path / f"{lang}.db"
    export_metrics(tools, CHARTS, out, runs=[{"ts": "2026-01-02T03:04:05+00:00", "mode": "local", "model": "none",
                                              "latency_ms": 7, "tool_calls": 1, "status": "ok"}],
                   dataset="synthetic", lang=lang)
    return sqlite3.connect(out)


def test_every_figure_has_a_spanish_name_and_a_tooltip_in_both_languages():
    drawn = {m for t in CHARTS.topics for m in t.metrics} - set(CHARTS.hidden)
    extra = {"result", "effective_rate_on_taxable_base", "withholding_rate_on_gross_work_income"}
    for metric in drawn | extra:
        assert CHARTS.text["es"]["titles"].get(metric), metric
        assert all(CHARTS.text["meanings"].get(metric, {}).get(lang) for lang in ("en", "es")), metric


def test_spanish_dashboards_use_the_form_words():
    assert {d["title"] for d in ES.values()} == {"De un vistazo", "Detalle", "Funcionamiento", "Preguntar"}
    text = "".join(render(d) for d in ES.values())
    for english in ("Salary", "Capital gains", "To pay", "Figure", "SYNTHETIC SAMPLE DATA", "over the years"):
        assert english not in text, english


def test_an_untranslated_phrase_stops_the_build():
    from src.viz.i18n import translate
    with pytest.raises(KeyError, match="Brand new panel"):
        translate({"title": "Brand new panel", "panels": [], "templating": {"list": []}}, {"phrases": {}})


@pytest.mark.parametrize("lang", ["en", "es"])
def test_every_query_runs_against_its_own_language(tools, tmp_path, lang):
    db = _db(tools, tmp_path, lang)
    built = ES if lang == "es" else EN
    meaning = db.execute("SELECT meaning FROM figures WHERE metric = 'work_income_gross'").fetchone()[0]
    for uid, dashboard in built.items():
        for title, sql in queries(dashboard):
            sql = sql.replace("meaning = '$metric'", f"meaning = '{meaning}'")
            assert db.execute(substitute(sql)).fetchall(), (uid, title)


def test_spanish_export_speaks_spanish_and_tooltips_cite_the_box(tools, tmp_path):
    db = _db(tools, tmp_path, "es")
    title, meaning = db.execute("SELECT title, meaning FROM figures WHERE metric = 'cd_interest'").fetchone()
    assert title == "Intereses de cuentas y depósitos"
    assert meaning.startswith(title) and "Casilla 0027 (Modelo 100, 2023)" in meaning
    assert "'" not in meaning  # it is quoted inside a query
    assert {r[0] for r in db.execute("SELECT outcome FROM results")} == {"A ingresar", "A devolver"}
    assert [r[1] for r in db.execute("PRAGMA table_info(grid)")][0] == "Concepto"


def test_repeated_panels_show_their_own_tooltip():
    for d in (*EN.values(), *ES.values()):
        for p in panels(d):
            if p.get("repeat"):
                assert p["description"] == "${metric}" and p["title"] == "${metric:text}"
                assert "meaning = '$metric'" in p["targets"][0]["queryText"]


def test_overview_figures_have_tooltips():
    for p in panels(EN["at-a-glance"]):
        if p["type"] in ("trend", "stat", "gauge") and p["title"]:
            assert p.get("description"), p["title"]


def test_committed_spanish_json_matches_generator():
    folder = ROOT / "docker" / "grafana" / "dashboards-es"
    assert {p.stem for p in folder.glob("*.json")} == set(ES)
    for uid, dashboard in ES.items():
        assert json.loads((folder / f"{uid}.json").read_text(encoding="utf-8")) == dashboard, uid


def test_coverage_grid_colours_the_spanish_words():
    grid = next(p for p in panels(ES["details"]) if p["title"] == "Qué años tienen cada concepto")
    assert {"con dato", "sin dato", "negativo"} <= set(grid["fieldConfig"]["defaults"]["mappings"][0]["options"])


def test_tooltip_quotes_the_form_with_its_box_number():
    real = SimpleNamespace(adapter=get_adapter("modelo_100_es", ROOT / "config" / "casilla_aliases.yaml"))
    points = {"points": [{"year": 2025, "casilla": "0027", "value": "1.00"}]}
    text = _meaning(real, CHARTS, "cd_interest", "Intereses", points, "es")
    assert text.endswith("Casilla 0027 (Modelo 100, 2025): «Intereses de cuentas, depósitos y de activos "
                         "financieros en general»")
