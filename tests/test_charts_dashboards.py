"""The committed dashboard files come from the generator, run on the export and do no tax math."""
import re
import sqlite3

import pytest

from src.config import ROOT
from src.viz.catalogue import load_charts
from src.viz.dashboards import build_dashboards, render
from src.viz.export import export_metrics

BUILT = build_dashboards(load_charts())
FOLDER = ROOT / "docker" / "grafana" / "dashboards"


def panels(dashboard):
    for p in dashboard["panels"]:
        yield p
        yield from p.get("panels", [])


def queries(dashboard):
    for p in panels(dashboard):
        for t in p.get("targets", []):
            assert t["queryText"] == t["rawQueryText"]
            yield p["title"], t["queryText"]
    for v in dashboard["templating"]["list"]:
        yield f"variable {v['name']}", v["query"]


@pytest.fixture
def db(tools, tmp_path):
    out = tmp_path / "metrics.db"
    runs = [{"ts": "2026-01-02T03:04:05+00:00", "mode": "local", "model": "none", "latency_ms": ms,
             "tool_calls": 1, "status": "ok"} for ms in (5, 9, 40)]
    export_metrics(tools, load_charts(), out, runs=runs, dataset="synthetic")
    conn = sqlite3.connect(out)
    yield conn
    conn.close()


def substitute(sql: str) -> str:
    values = {"topic": "work", "metric": "work_income_gross", "year": "2023", "base": "2022"}
    sql = sql.replace("meaning = '$metric'", "metric = '$metric'")  # repeated panels filter by tooltip text
    return re.sub(r"\$\{?(\w+)\}?", lambda m: values[m[1]], sql)


def test_committed_json_matches_generator():
    assert {p.stem for p in FOLDER.glob("*.json")} == set(BUILT)
    for uid, dashboard in BUILT.items():
        assert (FOLDER / f"{uid}.json").read_text(encoding="utf-8") == render(dashboard), uid


def test_dashboards_are_fixed_and_linked():
    for uid, d in BUILT.items():
        assert (d["uid"], d["id"], d["editable"]) == (uid, None, False) and "rag-tax" in d["tags"] and d["links"]
        assert any("FROM meta" in sql for _, sql in queries(d)), uid  # says synthetic or real
        ids = [p["id"] for p in panels(d)]
        assert len(ids) == len(set(ids)), uid


def test_every_query_runs_on_a_demo_export(db):
    for uid, dashboard in BUILT.items():
        for title, sql in queries(dashboard):
            assert db.execute(substitute(sql)).fetchall(), (uid, title)


def test_tax_queries_do_no_math():
    for uid, d in BUILT.items():
        for title, sql in queries(d):
            if "FROM runs" not in sql:
                expressions = sql.replace("SELECT * FROM", "")  # that star selects columns
                assert not re.search(r"\b(SUM|AVG|COUNT|ROUND|TOTAL)\s*\(| [*/] ", expressions), (uid, title)
        for p in panels(d):
            assert not p.get("transformations"), (uid, p["title"])


def test_nulls_are_not_connected():
    for d in BUILT.values():
        text = render(d)
        assert "COALESCE" not in text and '"spanNulls": true' not in text


def test_p95_latency(db):
    sql = next(s for t, s in queries(BUILT["operations"]) if "p95" in s)
    assert db.execute(sql).fetchone()[-1] == 9


TOPICS = [t.key for t in load_charts().topics]


def test_year_axis_is_text_not_money_or_percent():
    for uid, d in BUILT.items():
        for p in panels(d):
            if p["type"] == "barchart":
                x = p["options"]["xField"]
                units = [prop["value"] for o in p["fieldConfig"]["overrides"] if o["matcher"]["options"] == x
                         for prop in o["properties"] if prop["id"] == "unit"]
                assert units == ["string"], (uid, p["title"])


def _titled(uid, title):
    return next(p for p in panels(BUILT[uid]) if p["title"] == title)


def test_operations_shows_models_over_time():
    assert "model" in _titled("operations", "Runs per day, by model")["targets"][0]["queryText"]


def test_year_axes_hide_fractions_and_keep_the_last_year_visible():
    trends = [p for p in panels(BUILT["at-a-glance"]) if p["type"] == "trend"]
    assert len(trends) >= 6
    for p in trends:
        year = next(o for o in p["fieldConfig"]["overrides"] if o["matcher"]["options"] == "year")
        mappings = next(x["value"] for x in year["properties"] if x["id"] == "mappings")
        assert mappings[0]["options"]["2018.5"] == {"text": " "} and "2018" not in mappings[0]["options"]


def test_year_charts_leave_room_after_the_last_year(db):
    for p in (p for p in panels(BUILT["at-a-glance"]) if p["type"] == "trend"):
        rows = db.execute(substitute(p["targets"][0]["queryText"])).fetchall()
        *data, padding = rows
        assert [r[0] for r in rows] == sorted(r[0] for r in rows), p["title"]
        assert data[-1][0] < padding[0] < data[-1][0] + 0.5 and set(padding[1:]) == {None}
        # the SQLite plugin takes the column type from the first row: all must be fractions
        assert {type(r[0]) for r in rows} == {float}, p["title"]


def test_missing_values_are_grey_not_refunded_or_due():
    stats = [p for d in BUILT.values() for p in panels(d)
             if p["type"] == "stat" and "noValue" in p["fieldConfig"]["defaults"]]
    assert stats
    for p in stats:
        defaults = p["fieldConfig"]["defaults"]
        special = [m for m in defaults.get("mappings", []) if m["type"] == "special"]
        assert special and special[0]["options"]["match"] == "null+nan", p["title"]
        assert special[0]["options"]["result"] == {"text": defaults["noValue"], "color": "#8e8e8e", "index": 0}


def test_own_filings_get_no_banner_and_samples_stay_labelled():
    for uid, d in BUILT.items():
        banner = next(p for p in panels(d) if p["targets"][0]["queryText"] == "SELECT dataset FROM meta")
        shown = banner["fieldConfig"]["defaults"]["mappings"][0]["options"]
        assert shown["synthetic"]["text"] == "SYNTHETIC SAMPLE DATA", uid
        assert shown["real"] == {"text": " ", "color": "transparent", "index": 1}, uid


def test_there_are_four_dashboards():
    assert set(BUILT) == {"at-a-glance", "details", "operations", "ask"}


@pytest.mark.parametrize("key", TOPICS)
def test_details_show_the_figures_of_the_chosen_topic(db, key):
    variables = {v["name"]: v for v in BUILT["details"]["templating"]["list"]}
    assert list(variables) == ["topic", "metric", "year"]
    offered = {value for _, value in db.execute(variables["topic"]["query"])}
    with_data = {r[0] for r in db.execute("SELECT topic FROM figures WHERE has_data=1")}
    assert offered == with_data & set(TOPICS)  # an empty topic is not offered
    listed = {value for _, value in db.execute(variables["metric"]["query"].replace("$topic", key))}
    assert listed == {r[0] for r in db.execute("SELECT meaning FROM figures WHERE topic=? AND has_data=1", (key,))}
    assert variables["metric"]["multi"] and variables["metric"]["includeAll"]
    repeated = [p for p in panels(BUILT["details"]) if p.get("repeat") == "metric"]
    assert len(repeated) == 1 and repeated[0]["title"] == "${metric:text}"


def test_details_keep_the_whole_return(db):
    titles = {p["title"] for p in panels(BUILT["details"])}
    assert {"Which figures have data", "Sources", "Which years have each figure", "All boxes of $year"} <= titles
    grid = next(p for p in panels(BUILT["details"]) if p["title"] == "Which years have each figure")
    assert grid["gridPos"]["h"] > db.execute("SELECT COUNT(*) FROM grid").fetchone()[0]


def test_no_dashboard_has_overlapping_panels():
    for uid, d in BUILT.items():
        cells = set()
        for p in panels(d):
            g = p["gridPos"]
            own = {(x, y) for x in range(g["x"], g["x"] + g["w"]) for y in range(g["y"], g["y"] + g["h"])}
            assert not own & cells, (uid, p["title"])
            cells |= own


def test_the_comparison_table_lists_every_figure_with_data(db):
    compared = {r[0] for r in db.execute("SELECT metric FROM versus WHERE year=2023 AND base=2022")}
    with_data = {r[0] for r in db.execute("SELECT metric FROM figures WHERE has_data=1")}
    assert with_data <= compared and {"net_total", "effective_rate_on_taxable_base"} <= compared
