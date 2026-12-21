"""Building blocks for the generated Grafana dashboards."""
from __future__ import annotations

from typing import Any

DATASOURCE = {"type": "frser-sqlite-datasource", "uid": "rag_tax"}
NEUTRAL = "#8e8e8e"


def target(sql: str, *, time_series: bool = False, ref: str = "A") -> dict:
    out = {"datasource": DATASOURCE, "refId": ref, "queryText": sql, "rawQueryText": sql,
           "queryType": "time series" if time_series else "table"}
    if time_series:
        out["timeColumns"] = ["time"]
    return out


def panel(kind: str, title: str, sql: str, pos: tuple[int, int, int, int], *, options: dict | None = None,
          defaults: dict | None = None, overrides: list | None = None, time_series: bool = False,
          **extra: Any) -> dict:
    """`pos` is (x, y, width, height) on Grafana's 24-column grid."""
    x, y, w, h = pos
    return {"type": kind, "title": title, "datasource": DATASOURCE, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [target(sql, time_series=time_series)], "options": options or {},
            "fieldConfig": {"defaults": defaults or {}, "overrides": overrides or []}, **extra}


def fixed(colour: str) -> dict:
    return {"mode": "fixed", "fixedColor": colour}


def colour_by_name(name: str, colour: str) -> dict:
    return {"matcher": {"id": "byName", "options": name}, "properties": [{"id": "color", "value": fixed(colour)}]}


def by_sign(refund: str, due: str) -> dict:
    """Field defaults that colour negative values one way and positive the other."""
    steps = [{"color": refund, "value": None}, {"color": NEUTRAL, "value": 0}, {"color": due, "value": 0.005}]
    return {"color": {"mode": "thresholds"}, "thresholds": {"mode": "absolute", "steps": steps}}


def bars(title: str, sql: str, pos, x_field: str, *, unit: str = "currencyEUR", stacked: bool = False,
         defaults: dict | None = None, overrides: list | None = None, values: str = "auto",
         legend: bool = False, **extra: Any) -> dict:
    options = {"xField": x_field, "stacking": "normal" if stacked else "none", "showValue": values,
               "barWidth": 0.7, "groupWidth": 0.75, "barRadius": 0.05, "xTickLabelSpacing": 0,
               "legend": {"showLegend": legend, "placement": "bottom", "displayMode": "list"},
               "tooltip": {"mode": "multi" if legend else "single"}}
    merged = {"unit": unit, "decimals": 2, "custom": {"fillOpacity": 90, "lineWidth": 0}, **(defaults or {})}
    # the unit above applies to every field; the category axis must stay plain text
    x_text = {"matcher": {"id": "byName", "options": x_field}, "properties": [{"id": "unit", "value": "string"}]}
    return panel("barchart", title, sql, pos, options=options, defaults=merged,
                 overrides=[x_text, *(overrides or [])], **extra)


def table(title: str, sql: str, pos, *, overrides: list | None = None, **extra: Any) -> dict:
    return panel("table", title, sql, pos, options={"showHeader": True, "cellHeight": "sm"},
                 defaults={"custom": {"align": "auto", "filterable": True}}, overrides=overrides, **extra)


def stat(title: str, sql: str, pos, *, defaults: dict, fields: str = "/^value$/", values: bool = False,
         graph: str = "none", colour_mode: str = "value", text_mode: str = "auto", **extra: Any) -> dict:
    options = {"reduceOptions": {"values": values, "calcs": [] if values else ["last"], "fields": fields},
               "graphMode": graph, "colorMode": colour_mode, "textMode": text_mode, "justifyMode": "center",
               "orientation": "auto"}
    options.update(extra.pop("more_options", {}))
    if "noValue" in defaults:
        # otherwise a missing value takes the base threshold colour and reads as a refund
        missing = {"type": "special", "options": {"match": "null+nan", "result": {
            "text": defaults["noValue"], "color": NEUTRAL, "index": 0}}}
        defaults = {**defaults, "mappings": [*defaults.get("mappings", []), missing]}
    return panel("stat", title, sql, pos, options=options, defaults=defaults, **extra)


def marker(y: int = 0) -> dict:
    """Labels made-up figures; on the user's own filings the strip stays blank."""
    mapping = {"type": "value", "options": {
        "synthetic": {"text": "SYNTHETIC SAMPLE DATA", "color": "#8a70ea", "index": 0},
        "real": {"text": " ", "color": "transparent", "index": 1}}}
    return stat("", "SELECT dataset FROM meta", (0, y, 24, 2), fields="/^dataset$/",
                defaults={"mappings": [mapping]}, colour_mode="background", transparent=True, text_mode="value",
                more_options={"text": {"valueSize": 22}})


def variable(name: str, label: str, sql: str, *, multi: bool = False) -> dict:
    return {"type": "query", "name": name, "label": label, "datasource": DATASOURCE, "query": sql,
            "definition": sql, "refresh": 1, "sort": 0, "multi": multi, "includeAll": multi,
            "hide": 2 if multi else 0, "current": {"text": "All", "value": "$__all"} if multi else {}}


def dashboard(uid: str, title: str, panels: list[dict], variables: list[dict] | None = None) -> dict:
    number = 0
    for p in panels:
        for q in (p, *p.get("panels", [])):
            number += 1
            q["id"] = number
    link = {"type": "dashboards", "title": "Dashboards", "tags": ["rag-tax"], "asDropdown": True,
            "includeVars": False, "keepTime": True, "targetBlank": False}
    return {"uid": uid, "id": None, "title": title, "tags": ["rag-tax"], "editable": False, "schemaVersion": 41,
            "graphTooltip": 1, "timezone": "utc", "time": {"from": "2012-01-01T00:00:00Z", "to": "now"},
            "timepicker": {"hidden": True}, "links": [link], "templating": {"list": variables or []},
            "panels": panels}


def row(title: str, y: int, panels: list[dict] | None = None) -> dict:
    """A heading; with `panels` it starts collapsed and holds them."""
    return {"type": "row", "title": title, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1},
            "collapsed": panels is not None, "panels": panels or [], "options": {}}
