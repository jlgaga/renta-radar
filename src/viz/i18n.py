"""Turn a generated dashboard into another language. Every visible phrase must be in the table."""
from __future__ import annotations

import copy
import re
from typing import Any

_ALIAS = re.compile(r'\bAS (?:"([^"]+)"|([A-Z]\w*))')  # column names a person reads are capitalised or quoted
_PLAIN = {"value", "p50", "p95", "year", "run", "day", "runs", "time", "label", "latency_ms",
          "status", "model", "tool_calls", "local", "public", "__text", "__value", "TEXT", "REAL", "INT"}
_TEXT_KEYS = {"title", "description", "label", "text", "noValue"}


def translate(dashboard: dict, text: dict) -> dict:
    """A copy of `dashboard` in the language of `text`; KeyError names the first missing phrase."""
    phrases = text["phrases"]
    words = text.get("words", {})

    def say(phrase: str) -> str:
        if phrase in phrases:
            return phrases[phrase]
        if "${" in phrase and ":" not in phrase.split("${")[0]:
            return phrase  # a Grafana variable, filled in from translated data
        head, sep, tail = phrase.partition(": $")
        if sep and head in phrases:
            return f"{phrases[head]}{sep}{tail}"
        raise KeyError(f"no translation for {phrase!r}")

    def column(name: str) -> str:
        return name if name in _PLAIN else say(name)

    def sql(query: str) -> str:
        return _ALIAS.sub(lambda m: m[0] if (m[1] or m[2]) in _PLAIN else f'AS "{say(m[1] or m[2])}"', query)

    def walk(node: Any, key: str = "") -> Any:
        if isinstance(node, dict):
            out = {k: walk(v, k) for k, v in node.items()}
            matcher = node.get("matcher")
            if matcher and matcher["id"] == "byName":
                out["matcher"] = {**matcher, "options": column(matcher["options"])}
            if node.get("type") == "value" and isinstance(node.get("options"), dict):
                # value mappings are keyed by the words the export writes
                out["options"] = {words.get(k, k): v for k, v in out["options"].items()}
            return out
        if isinstance(node, list):
            return [walk(v, key) for v in node]
        if isinstance(node, str) and node:
            if key in ("queryText", "rawQueryText", "query", "definition"):
                return sql(node)
            if key in _TEXT_KEYS and key != "current":
                return say(node)
        return node

    source = copy.deepcopy(dashboard)
    for variable in source["templating"]["list"]:
        variable["current"] = variable.get("current") or {}
    out = walk({k: v for k, v in source.items() if k != "templating"})
    out["templating"] = {"list": [
        {**walk({k: v for k, v in var.items() if k != "current"}), "current": var["current"]}
        for var in source["templating"]["list"]]}
    return out
