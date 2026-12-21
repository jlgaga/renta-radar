"""Run every panel and variable query of the loaded dashboards against a running Grafana.

    make charts DEMO=1 && make check-dashboards
Exits 1 if a dashboard is missing, a query errors or a query returns no rows.
"""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:3000"
ROOT = Path(__file__).resolve().parents[1]
_CHOICE = ROOT / "outputs" / "charts" / "lang"  # written by `make charts`
_SUFFIX = "-es" if _CHOICE.exists() and _CHOICE.read_text().strip() == "es" else ""
FOLDER = ROOT / "docker" / "grafana" / f"dashboards{_SUFFIX}"


def _call(path: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(BASE + path, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 (fixed local url)
        return json.load(response)


def _query(sql: str, target: dict | None = None) -> list[list]:
    """Rows as columns of values; raises RuntimeError with Grafana's message."""
    query = {**(target or {"datasource": {"type": "frser-sqlite-datasource", "uid": "rag_tax"},
                           "queryType": "table", "refId": "A"}), "queryText": sql, "rawQueryText": sql}
    try:
        result = _call("/api/ds/query", {"queries": [query], "from": "0", "to": "4000000000000"})["results"]["A"]
    except urllib.error.HTTPError as exc:
        raise RuntimeError(exc.read()[:300].decode(errors="replace")) from exc
    if result.get("error"):
        raise RuntimeError(result["error"])
    return [column for frame in result.get("frames", []) for column in frame["data"]["values"]]


def _fill(sql: str, values: dict[str, str]) -> str:
    return re.sub(r"\$\{?(\w+)\}?", lambda m: values[m[1]], sql)


def check(uid: str) -> tuple[int, list[str]]:
    dashboard = _call(f"/api/dashboards/uid/{uid}")["dashboard"]
    values: dict[str, str] = {}
    errors: list[str] = []
    count = 0
    for var in dashboard["templating"]["list"]:
        count += 1
        columns = _query(_fill(var["query"], values))
        if not columns or not columns[0]:
            return count, [f"{uid}: variable {var['name']} has no values"]
        values[var["name"]] = str(columns[-1][0])
    panels = [q for p in dashboard["panels"] for q in (p, *p.get("panels", []))]
    for panel in panels:
        for target in panel.get("targets", []):
            count += 1
            try:
                columns = _query(_fill(target["queryText"], values), target)
                if not columns or not columns[0]:
                    errors.append(f"{uid}: '{panel['title']}' returned no rows")
            except RuntimeError as exc:
                errors.append(f"{uid}: '{panel['title']}': {exc}")
    return count, errors


def main() -> int:
    errors: list[str] = []
    total = 0
    for path in sorted(FOLDER.glob("*.json")):
        try:
            count, found = check(path.stem)
        except (OSError, RuntimeError) as exc:
            count, found = 0, [f"{path.stem}: {exc}"]
        total += count
        errors += found
    print("\n".join(errors))
    print(f"checked {total} queries on {len(list(FOLDER.glob('*.json')))} dashboards: {len(errors)} problem(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
