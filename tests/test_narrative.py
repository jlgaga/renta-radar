"""Multi-year answers are summarised in Python: exact, and no year silently skipped."""
import pytest

from src.client.cli import answer, build_parser
from src.client.planner import plan, run_plan
from src.client.render import narrate
from src.config import load_settings
from src.routing.llm_router import LLMResult, LLMRouter


def _text(question, tools):
    return narrate(run_plan(plan(question, tools.adapter, tools.ledger.years()), tools))


def test_comparison_states_ends_change_average_and_extremes(tools):
    text = _text("salary 2021 to 2023", tools)
    for part in ("Work income gross, 2021–2023", "3 years with a value",
                 "from 46,800.00 (2021, casilla 0003) to 55,900.00 (2023, casilla 0003)",
                 "change +9,100.00 (+19.44%)", "Average 51,680.00", "highest 55,900.00 (2023)",
                 "lowest 46,800.00 (2021)"):
        assert part in text, part
    assert "Total" not in text


def test_totals_appear_only_when_a_summary_was_asked_for_and_gaps_are_named(tools):
    text = _text("total salary 2022 to 2024", tools)
    assert "Total 108,240.00" in text and "No value for 2024" in text
    assert "change +3,560.00 (+6.80%)" in text


@pytest.mark.parametrize("question,part", [
    ("salary 2010 to 2011", "no value in any of the years asked"),
    ("cuota 2021 to 2023", "matches more than one box"),
])
def test_nothing_is_made_up(tools, question, part):
    assert part in _text(question, tools)


def test_single_value_questions_are_left_to_the_model(tools):
    assert _text("salary 2022", tools) == ""


def _ask(tools, monkeypatch, capsys, question, mode="local", **kw):
    sent = []

    def fake(self, prep):
        sent.append(prep)
        return LLMResult("model prose", "fake", 1)

    monkeypatch.setattr(LLMRouter, "complete", fake)
    answer(question, tools, load_settings("demo"), mode, kw.pop("no_llm", False), **kw)
    return sent, capsys.readouterr().out


def test_local_comparison_does_not_call_the_model(tools, monkeypatch, capsys):
    sent, out = _ask(tools, monkeypatch, capsys, "salary 2021 to 2023")
    assert not sent and "Average 51,680.00" in out and "Sources:" in out and "| 2022 |" in out


def test_no_llm_still_shows_the_python_summary(tools, monkeypatch, capsys):
    sent, out = _ask(tools, monkeypatch, capsys, "salary 2021 to 2023", no_llm=True)
    assert not sent and "Average 51,680.00" in out


@pytest.mark.parametrize("mode,flags", [("local", {"force_llm": True}), ("public", {})])
def test_model_is_used_when_asked_for(tools, monkeypatch, capsys, mode, flags):
    sent, out = _ask(tools, monkeypatch, capsys, "salary 2021 to 2023", mode, **flags)
    assert len(sent) == 1 and "model prose" in out


def test_llm_flag_exists_and_excludes_no_llm():
    assert build_parser().parse_args(["ask", "q", "--llm"]).llm is True
    with pytest.raises(SystemExit):
        build_parser().parse_args(["ask", "q", "--llm", "--no-llm"])
