"""Generate the Grafana dashboard JSON.  Run: uv run python -m src.viz.dashboards

Panels only select rows the export wrote; every tax figure was computed by the Python tools.
"""
from __future__ import annotations

import json

from src.config import ROOT
from src.viz.catalogue import ChartsConfig, load_charts
from src.viz.i18n import translate
from src.viz.panels import (
    NEUTRAL,
    bars,
    by_sign,
    colour_by_name,
    dashboard,
    fixed,
    marker,
    panel,
    row,
    stat,
    table,
    variable,
)

UP, DOWN = "#00a888", "#e5484d"
OUTPUT = ROOT / "docker" / "grafana" / "dashboards"
RATES = {"effective_rate_on_taxable_base": ("Effective rate", "#257de0"),
         "withholding_rate_on_gross_work_income": ("Withholding rate", "#00a888")}
MIX_TITLES = {"work_income_gross": "Salary", "cd_interest": "Interest", "capital_gains_savings": "Capital gains",
              "dividend_income": "Dividends"}
YEARS = "(SELECT DISTINCT year FROM tax_points) y"
# a numeric year axis also gets ticks between the years; these are shown blank
BETWEEN_YEARS = {f"{year + part / 100:g}": {"text": " "}
                 for year in range(2000, 2041) for part in (20, 25, 40, 50, 60, 75, 80)}


def _wide(series: dict[str, str]) -> str:
    """One row per year and one column per metric, without aggregating; a missing value stays NULL."""
    cols = ", ".join(f'm{i}.value AS "{title}"' for i, title in enumerate(series.values()))
    joins = " ".join(f"LEFT JOIN tax_points m{i} ON m{i}.year = y.year AND m{i}.metric = '{metric}'"
                     for i, metric in enumerate(series))
    return f"SELECT CAST(y.year AS TEXT) AS year, {cols} FROM {YEARS} {joins} ORDER BY y.year"


def _evolution(title: str, series: dict[str, tuple[str, str]], pos, *, about: str,
               unit: str = "currencyEUR") -> dict:
    """Line and area over the years. `series` is {metric: (legend name, colour)}; gaps stay open."""
    by_name = {m: name for m, (name, _) in series.items()}
    query = _wide(by_name).replace("CAST(y.year AS TEXT) AS year", "CAST(y.year AS REAL) AS year")  # numeric x
    # an empty stretch after the last year, or the panel edge cuts its label in half
    empty = ", NULL" * len(series)
    query = query.replace(" ORDER BY y.year", f" UNION ALL SELECT MAX(year) + 0.4{empty} FROM tax_points ORDER BY 1")
    year_text = {"matcher": {"id": "byName", "options": "year"}, "properties": [
        {"id": "unit", "value": "string"}, {"id": "decimals", "value": 0},
        {"id": "mappings", "value": [{"type": "value", "options": BETWEEN_YEARS}]}]}
    custom = {"drawStyle": "line", "lineWidth": 3, "fillOpacity": 30, "gradientMode": "opacity",
              "showPoints": "always", "pointSize": 9, "spanNulls": False}
    return panel("trend", title, query, pos, description=about,
                 defaults={"unit": unit, "decimals": 2, "custom": custom},
                 overrides=[year_text, *(colour_by_name(name, colour) for name, colour in series.values())],
                 options={"xField": "year", "tooltip": {"mode": "multi"},
                          "legend": {"showLegend": len(series) > 1, "placement": "bottom", "displayMode": "list"}})


def _change_cells() -> list:
    """Green for a rise, red for a fall, read from the sign of the text Python wrote."""
    mappings = [{"type": "value", "options": {"0.00": {"color": NEUTRAL, "index": 0}}},
                {"type": "regex", "options": {"pattern": "^-.*", "result": {"color": DOWN, "index": 1}}},
                {"type": "regex", "options": {"pattern": "^[0-9].*", "result": {"color": UP, "index": 2}}}]
    cells = [{"id": "custom.cellOptions", "value": {"type": "color-text"}}, {"id": "mappings", "value": mappings}]
    return [{"matcher": {"id": "byName", "options": name}, "properties": cells} for name in ("Difference", "Change %")]


def _grid_table(pos) -> dict:
    colours = {"value": UP, "below zero": "#e76624", "zero": NEUTRAL, "gap": "#4a4d55", "ambiguous": "#d28e05"}
    mapping = {"type": "value", "options": {word: {"color": colour, "index": i}
                                            for i, (word, colour) in enumerate(colours.items())}}
    figure = {"matcher": {"id": "byName", "options": "Figure"}, "properties": [
        {"id": "custom.cellOptions", "value": {"type": "auto"}}, {"id": "custom.width", "value": 320}]}
    return panel("table", "Which years have each figure", "SELECT * FROM grid", pos,
                 options={"showHeader": True, "cellHeight": "sm"}, overrides=[figure],
                 defaults={"custom": {"align": "center", "cellOptions": {"type": "color-background"}},
                           "mappings": [mapping]})


def _count_bars(title: str, column: str, pos) -> dict:
    return bars(title, f"SELECT CAST({column} AS TEXT) AS \"{column}\", COUNT(*) AS runs FROM runs "
                f"GROUP BY {column} ORDER BY {column}", pos, column, unit="short",
                defaults={"color": fixed("#257de0"), "decimals": 0})


def _percentile(fraction: float) -> str:
    return (f"(SELECT latency_ms FROM runs ORDER BY latency_ms LIMIT 1 "
            f"OFFSET (SELECT CAST((COUNT(*) - 1) * {fraction} AS INT) FROM runs))")


def operations(charts: ChartsConfig) -> dict:
    checks = [{"matcher": {"id": "byName", "options": "Result"}, "properties": [
        {"id": "custom.cellOptions", "value": {"type": "color-background"}},
        {"id": "mappings", "value": [{"type": "value", "options": {
            "pass": {"color": "#00a888", "index": 0}, "fail": {"color": "#e5484d", "index": 1},
            "skipped": {"color": NEUTRAL, "index": 2}}}]}]}]
    panels = [marker()]
    panels.append(bars(
        "Questions per day, by mode",
        "SELECT date(ts) AS day, SUM(mode = 'local') AS local, SUM(mode = 'public') AS public FROM runs "
        "GROUP BY date(ts) ORDER BY day", (0, 2, 16, 8), "day", unit="short", stacked=True, legend=True, values="never",
        defaults={"decimals": 0},
        overrides=[colour_by_name("local", "#257de0"), colour_by_name("public", "#e76624")]))
    panels.append(stat(
        "Response time", f"SELECT {_percentile(0.5)} AS \"p50\", {_percentile(0.95)} AS \"p95\"", (16, 2, 8, 8),
        fields="/^p(50|95)$/", defaults={"unit": "ms", "color": fixed("#8a70ea")}, text_mode="value_and_name"))
    # numbered runs, not a time axis: runs bunch in minutes and a calendar axis is mostly empty
    panels.append(panel(
        "trend", "Response time of each run, oldest first", "SELECT rowid AS run, latency_ms FROM runs ORDER BY rowid",
        (0, 10, 24, 8),
        defaults={"unit": "ms", "color": fixed("#8a70ea"), "custom": {
            "drawStyle": "bars", "fillOpacity": 70, "lineWidth": 1, "showPoints": "never", "spanNulls": False}},
        options={"xField": "run", "legend": {"showLegend": False}, "tooltip": {"mode": "single"}},
        overrides=[{"matcher": {"id": "byName", "options": "run"}, "properties": [{"id": "unit", "value": "string"}]}]))
    panels.append(_count_bars("Outcomes", "status", (0, 18, 8, 8)))
    panels.append(_count_bars("Models used", "model", (8, 18, 8, 8)))
    panels.append(_count_bars("Tool calls per run", "tool_calls", (16, 18, 8, 8)))
    panels.append(table("Data health: reconciliation", "SELECT year AS Year, rule AS \"Check\", result AS Result "
                        "FROM checks ORDER BY year DESC, rule", (0, 26, 16, 10), overrides=checks))
    panels.append(table("Last export", "SELECT exported_at AS \"Exported (UTC)\", schema_version AS \"Ledger schema\", "
                        "dataset AS Data FROM meta", (16, 26, 8, 10)))
    panels.append(table("Runs per day, by model", "SELECT date(ts) AS Day, model AS Model, COUNT(*) AS Runs FROM runs "
                        "GROUP BY date(ts), model ORDER BY date(ts) DESC, model", (0, 36, 24, 8)))
    return dashboard("operations", "Operations", panels)


def details(charts: ChartsConfig) -> dict:
    """One topic at a time, figure by figure, then the whole return behind it."""
    # Grafana can only put a repeated panel's own variable in its description, so the value is the text
    figures = variable("metric", "Figure", "SELECT title AS __text, meaning AS __value FROM figures "
                       "WHERE topic = '$topic' AND has_data = 1 ORDER BY position", multi=True)
    per_figure = bars(
        "${metric:text}", "SELECT CAST(year AS TEXT) AS year, value FROM tax_points WHERE metric = "
        "(SELECT metric FROM figures WHERE meaning = '$metric') ORDER BY year", (0, 3, 8, 8), "year",
        unit="locale", values="never", defaults={"color": fixed("#257de0")}, description="${metric}",
        repeat="metric", repeatDirection="h", maxPerRow=3)
    sources = [
        table("Which figures have data",
              "SELECT title AS Figure, coverage AS Coverage, meaning AS Meaning FROM figures "
              "WHERE topic = '$topic' ORDER BY has_data DESC, position", (0, 12, 24, 10)),
        table("Sources", "SELECT p.year AS Year, p.title AS Figure, s.casilla AS Box, s.page AS Page, "
              "p.value_text AS Value, p.status AS Status, p.note AS Note FROM tax_points p "
              "LEFT JOIN tax_sources s ON s.year = p.year AND s.metric = p.metric "
              "WHERE p.topic = '$topic' ORDER BY p.year DESC, p.title, s.casilla", (0, 22, 24, 14))]
    boxes = table("All boxes of $year", "SELECT casilla AS Box, official_name AS Name, value_text AS Value, "
                  "page AS Page FROM boxes WHERE year = $year ORDER BY casilla", (0, 64, 24, 16))
    return dashboard("details", "Details", [
        marker(), row("Figures", 2), per_figure, row("Coverage and sources", 11), *sources,
        row("The whole return", 36), _grid_table((0, 37, 24, 27)), boxes], [
        variable("topic", "Topic", "SELECT title AS __text, topic AS __value FROM topics ORDER BY position"),
        figures,
        variable("year", "Year (all boxes)", "SELECT DISTINCT year FROM boxes ORDER BY year DESC")])


def _lines(title: str, table_name: str, series: dict[str, tuple[str, str]], pos, *, about: str,
           unit: str = "percent") -> dict:
    """`_evolution`, reading another yearly table."""
    out = _evolution(title, series, pos, about=about, unit=unit)
    for t in out["targets"]:
        for key in ("queryText", "rawQueryText"):
            t[key] = t[key].replace("tax_points", table_name)
    return out


def _pie(title: str, sql: str, pos, *, about: str, colours: dict[str, str], unit: str, rows: bool,
         donut: bool = True) -> dict:
    """Slices from columns (one row) or, with `rows`, one slice per row named by its text field."""
    return panel(
        "piechart", title, sql, pos, description=about,
        options={"pieType": "donut" if donut else "pie", "displayLabels": ["percent"],
                 "tooltip": {"mode": "single"},
                 "reduceOptions": {"values": rows, "calcs": [] if rows else ["last"],
                                   "fields": "/^value$/" if rows else ""},
                 "legend": {"showLegend": True, "placement": "bottom", "displayMode": "list"}},
        defaults={"unit": unit, "decimals": 2},
        overrides=[colour_by_name(name, c) for name, c in colours.items()])


def _heatmap(title: str, table_name: str, pos, *, about: str, steps: list[tuple]) -> dict:
    """Figures down, years across, each cell coloured by its percentage."""
    figure = {"matcher": {"id": "byName", "options": "Figure"}, "properties": [
        {"id": "custom.cellOptions", "value": {"type": "auto"}}, {"id": "custom.width", "value": 300},
        {"id": "unit", "value": "string"}]}
    missing = {"type": "special", "options": {"match": "null+nan", "result": {
        "text": "—", "color": "transparent", "index": 0}}}
    return panel("table", title, f"SELECT * FROM {table_name}", pos, description=about,
                 options={"showHeader": True, "cellHeight": "sm"}, overrides=[figure],
                 defaults={"unit": "percent", "decimals": 1, "mappings": [missing],
                           "custom": {"align": "center", "cellOptions": {"type": "color-background"}},
                           "color": {"mode": "thresholds"}, "thresholds": {
                               "mode": "absolute", "steps": [{"color": c, "value": v} for v, c in steps]}})


def at_a_glance(charts: ChartsConfig) -> dict:
    """One page: the latest year, then how everything moved, in percentages and shapes."""
    colour = {t.key: t.colour for t in charts.topics}
    mix = {m: MIX_TITLES.get(m, m) for m in charts.income_mix}
    mix_colours = {mix[m]: c for m, c in charts.income_mix.items()}
    meaning = {m: t["en"] for m, t in charts.text["meanings"].items()}
    salary, income, gains, tax = colour["work"], colour["capital_income"], colour["capital_gains"], colour["tax"]
    headlines = [("work_income_gross", "Salary", salary), ("capital_income_savings", "Capital income", income),
                 ("capital_gains_savings", "Capital gains", gains), ("cuota_liquida", "Net tax", tax)]

    def chosen(column: str, metric: str) -> str:
        return f"SELECT {column} AS value FROM versus WHERE metric = '{metric}' AND year = $year AND base = $base"

    panels = [marker(), row("$year compared with $base", 2), row("Over the years", 61)]
    for i, (metric, name, c) in enumerate(headlines):
        panels.append(stat(
            f"{name}, $year (€)", chosen("value", metric), (i * 5, 3, 5, 4), description=meaning[metric],
            colour_mode="background",
            defaults={"unit": "locale", "decimals": 2, "color": fixed(c), "noValue": "no value"}))
        panels.append(stat(
            f"{name} vs $base (%)", chosen("pct", metric), (i * 5, 7, 5, 3),
            description="How the chosen year differs from the year compared with, in percent.",
            defaults={"unit": "percent", "decimals": 1, "color": fixed(c), "noValue": "nothing to compare"}))
    rate = "effective_rate_on_taxable_base"
    panels.append(stat(
        "Rate, $year (%)", chosen("value", rate), (20, 3, 4, 4), description=meaning[rate],
        colour_mode="background",
        defaults={"unit": "percent", "decimals": 2, "color": fixed("#8a70ea"), "noValue": "no value"}))
    panels.append(stat(
        "Rate vs $base (points)", chosen("delta", rate), (20, 7, 4, 3),
        description="Effective rate of the chosen year minus that of the year compared with.",
        defaults={"unit": "locale", "decimals": 2, "color": fixed("#8a70ea"), "noValue": "nothing to compare"}))

    kept = [("net_work", "salary", salary), ("net_capital", "capital income", income),
            ("net_gains", "capital gains", gains), ("net_total", "total", "#8a70ea")]
    for i, (metric, name, c) in enumerate(kept):
        panels.append(stat(
            f"Kept from {name}, $year (€)" if metric != "net_total" else "Kept in total, $year (€)",
            chosen("value", metric), (i * 6, 10, 6, 4), description=meaning[metric], colour_mode="background",
            defaults={"unit": "locale", "decimals": 2, "color": fixed(c), "noValue": "no value"}))
        panels.append(stat(
            f"{name.capitalize()} kept vs $base (%)", chosen("pct", metric), (i * 6, 14, 6, 3),
            description="How the money kept differs from the year compared with, in percent.",
            defaults={"unit": "percent", "decimals": 1, "color": fixed(c), "noValue": "nothing to compare"}))
    names = {"salary": "Salary", "capital income": "Capital income", "capital gains": "Capital gains",
             "total": "Total"}
    panels.append(_lines("Money kept over the years", "takehome", {m: (names[n], c) for m, n, c in kept},
                         (0, 62, 14, 9), unit="currencyEUR",
                         about="Money kept by source, and in total after the tax of the year. Calculated."))
    panels.append(_lines("Share of income kept (%)", "takehome",
                         {m.replace("net_", "kept_"): (names[n], c) for m, n, c in kept}, (14, 62, 10, 9),
                         about="Money kept as a percentage of the income of that source."))
    cols = ", ".join(f'm{i}.value_text AS "{name}"' for i, name in enumerate(
        ("Kept: salary", "Kept: capital income", "Kept: capital gains", "Kept: total")))
    joins = " ".join(f"LEFT JOIN takehome m{i} ON m{i}.year = y.year AND m{i}.metric = '{metric}'"
                     for i, (metric, _, _) in enumerate(kept))
    panels.append(table(
        "Money kept, year by year",
        f"SELECT CAST(y.year AS TEXT) AS Year, m3.gross_text AS \"Total income\", "
        f"m3.deducted_text AS \"Social security and tax\", {cols}, k.value_text AS \"Kept %\" "
        f"FROM {YEARS} {joins} LEFT JOIN takehome k ON k.year = y.year AND k.metric = 'kept_total' "
        "ORDER BY y.year DESC", (0, 79, 24, 17),
        description="Calculated from boxes of each return. Social security and tax is what was taken from "
                    "the total income."))

    panels.append(_evolution("Salary over the years", {"work_income_gross": ("Salary", salary)}, (0, 71, 12, 8),
                             about=meaning["work_income_gross"]))
    panels.append(_evolution("Savings income over the years", {
        "capital_income_savings": ("Capital income", income), "capital_gains_savings": ("Capital gains", gains)},
        (12, 71, 12, 8), about="Capital income and net capital gains. Below zero is a loss."))
    panels.append(_lines("Change on the year before (%)", "yoy", {
        "work_income_gross": ("Salary", salary), "capital_income_savings": ("Capital income", income),
        "cuota_liquida": ("Net tax", tax)}, (0, 96, 24, 8),
        about="How much each grew or fell. Capital gains swing too much to share this scale; see the heatmap."))
    panels.append(_evolution("Tax rates over the years", dict(RATES), (0, 133, 14, 9), unit="percent",
                             about=" ".join(meaning[m] for m in RATES)))

    panels.append(table(
        "$year against $base",
        "SELECT title AS Figure, base_text AS \"Compared with\", value_text AS \"Chosen year\", "
        "delta_text AS Difference, pct_text AS \"Change %\", status AS Status FROM versus "
        "WHERE year = $year AND base = $base ORDER BY rowid", (0, 17, 24, 35), overrides=_change_cells(),
        description="Every key figure of the chosen year beside the year compared with."))
    panels.append(panel(
        "bargauge", "Effective rate, every year",
        "SELECT CAST(year AS TEXT) AS year, value FROM tax_points "
        "WHERE metric = 'effective_rate_on_taxable_base' ORDER BY year", (14, 133, 10, 9),
        description=meaning["effective_rate_on_taxable_base"],
        options={"reduceOptions": {"values": True, "calcs": [], "fields": "/^value$/"},
                 "orientation": "horizontal", "displayMode": "gradient", "valueMode": "color",
                 "showUnfilled": True},
        defaults={"unit": "percent", "decimals": 2, "min": 0, "max": 50,
                  "color": {"mode": "continuous-BlPu"}}))
    cols = ", ".join(f'CASE WHEN m{i}.value > 0 THEN m{i}.value END AS "{name}"'
                     for i, name in enumerate(mix.values()))
    joins = " ".join(f"LEFT JOIN tax_points m{i} ON m{i}.year = y.year AND m{i}.metric = '{metric}'"
                     for i, metric in enumerate(mix))
    panels.append(_pie("$year: where the income came from",
                       f"SELECT {cols} FROM (SELECT $year AS year) y {joins}", (0, 52, 12, 9),
                       about="Losses are left out.", colours=mix_colours, unit="currencyEUR", rows=False))
    every = ", ".join(f'm{i}.value AS "{name}"' for i, name in enumerate(mix.values()))
    every_joins = " ".join(f"LEFT JOIN shares_total m{i} ON m{i}.metric = '{metric}'" for i, metric in enumerate(mix))
    panels.append(_pie("All years together", f"SELECT {every} FROM (SELECT 1) one {every_joins}", (16, 117, 8, 9),
                       about="Each source over every year held. Losses are left out.",
                       colours=mix_colours, unit="currencyEUR", rows=False, donut=False))

    share_cols = ", ".join(f'm{i}.share AS "{name}"' for i, name in enumerate(mix.values()))
    share_joins = " ".join(f"LEFT JOIN shares m{i} ON m{i}.year = y.year AND m{i}.metric = '{metric}'"
                           for i, metric in enumerate(mix))
    panels.append(bars("Share of income by source (%)",
                       f"SELECT CAST(y.year AS TEXT) AS year, {share_cols} FROM {YEARS} {share_joins} "
                       "ORDER BY y.year", (0, 117, 16, 9), "year", unit="percent", stacked=True, legend=True,
                       values="never", defaults={"min": 0, "max": 100, "decimals": 1},
                       overrides=[colour_by_name(n, c) for n, c in mix_colours.items()],
                       description="Share of the positive amounts declared each year."))
    panels.append(_pie(
        "$year: the two tax bases",
        "SELECT g.value AS \"General\", s.value AS \"Savings\" FROM (SELECT $year AS year) y "
        "LEFT JOIN tax_points g ON g.year = y.year AND g.metric = 'base_general' "
        "LEFT JOIN tax_points s ON s.year = y.year AND s.metric = 'base_ahorro'", (12, 52, 12, 9),
        about="Income taxed on the general scale and on the savings scale.",
        colours={"General": salary, "Savings": "#8a70ea"}, unit="currencyEUR", rows=False))

    panels.append(_heatmap(
        "Heatmap: change on the year before (%)", "heat_change", (0, 104, 24, 13),
        about="Blue rose, orange fell, grey moved less than 5 %. A dash means there is no earlier value.",
        steps=[(None, "#b8500f"), (-25, "#e76624"), (-5, "#6b6e75"), (5, "#3d8be3"), (25, "#1b5fb4")]))
    panels.append(_heatmap(
        "Heatmap: share of income (%)", "heat_share", (0, 126, 24, 7),
        about="Share of the positive amounts declared each year.",
        steps=[(None, "#3b3f46"), (1, "#14594c"), (10, "#00806a"), (50, "#00a888")]))
    panels.append(bars("Refund or payment by year", "SELECT CAST(year AS TEXT) AS year, value AS \"Result\" "
                       "FROM results ORDER BY year", (0, 142, 24, 8), "year",
                       defaults={**by_sign(charts.refund_colour, charts.due_colour),
                                 "custom": {"fillOpacity": 90, "lineWidth": 0}},
                       description="Positive: paid with the return. Negative: refunded."))
    return dashboard("at-a-glance", "At a glance", panels, [
        variable("year", "Year", "SELECT DISTINCT year FROM versus ORDER BY year DESC"),
        # earlier years first, the closest on top, so the default is the year before
        variable("base", "Compare with", "SELECT DISTINCT base FROM versus WHERE year = $year "
                 "ORDER BY base > $year, CASE WHEN base < $year THEN -base ELSE base END")])


CHAT_URL = "http://127.0.0.1:8000/"
CHAT_HINT = {"en": "Blank below? <code>make charts</code> starts the chat.",
             "es": "¿En blanco? <code>make charts</code> arranca el chat."}


def ask(lang: str) -> dict:
    """The chat service in a frame. It has its own page: Grafana runs no model and reads no ledger."""
    html = (f'<p style="margin:0 0 8px">{CHAT_HINT[lang]}</p>'
            f'<iframe src="{CHAT_URL}?lang={lang}" title="chat" '
            'style="width:100%;height:calc(100% - 32px);border:0"></iframe>')
    frame = {"type": "text", "title": "", "transparent": True, "gridPos": {"x": 0, "y": 2, "w": 24, "h": 20},
             "options": {"mode": "html", "content": html}}
    return dashboard("ask", "Ask", [marker(), frame])


def build_dashboards(charts: ChartsConfig, lang: str = "en") -> dict[str, dict]:
    built = [at_a_glance(charts), details(charts), operations(charts), ask(lang)]
    if lang == "es":
        meanings = charts.text["meanings"]
        phrases = {**charts.text["es"]["phrases"], **{m["en"]: m["es"] for m in meanings.values()}}
        rates = [meanings[m] for m in RATES]
        phrases[" ".join(m["en"] for m in rates)] = " ".join(m["es"] for m in rates)
        built = [translate(d, {"phrases": phrases, "words": charts.text["es"]["words"]}) for d in built]
    return {d["uid"]: d for d in built}


def render(built: dict) -> str:
    return json.dumps(built, indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    charts = load_charts()
    for lang, folder in (("en", OUTPUT), ("es", OUTPUT.with_name(f"{OUTPUT.name}-es"))):
        folder.mkdir(parents=True, exist_ok=True)
        for uid, built in build_dashboards(charts, lang).items():
            (folder / f"{uid}.json").write_text(render(built), encoding="utf-8")
        print(f"wrote {folder.name}/")


if __name__ == "__main__":
    main()
