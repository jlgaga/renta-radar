"""Which figures the dashboards show, in what order and colour (config/charts.yaml)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from src.config import ROOT


@dataclass(frozen=True)
class Topic:
    key: str
    title: str
    colour: str
    metrics: tuple[str, ...]


@dataclass(frozen=True)
class ChartsConfig:
    topics: tuple[Topic, ...]
    income_mix: dict[str, str]  # alias -> colour, in stacking order
    result: tuple[str, ...]  # first alias the catalogue defines wins
    refund_colour: str
    due_colour: str
    titles: dict[str, str]  # alias -> plain-language name
    hidden: tuple[str, ...] = ()  # aliases never drawn
    highlights: tuple[str, ...] = ()  # rows of the year-on-year heatmap
    text: dict = field(default_factory=dict)  # other languages and tooltips: config/charts_text.yaml


def load_charts(path: Path = ROOT / "config" / "charts.yaml") -> ChartsConfig:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    topics = tuple(Topic(k, t["title"], t["colour"], tuple(t["metrics"])) for k, t in raw["topics"].items())
    return ChartsConfig(topics, dict(raw["income_mix"]), tuple(raw["result"]),
                        raw["refund_colour"], raw["due_colour"], dict(raw["titles"]),
                        tuple(raw.get("hidden", ())), tuple(raw.get("highlights", ())),
                        yaml.safe_load(path.with_name("charts_text.yaml").read_text(encoding="utf-8")))
