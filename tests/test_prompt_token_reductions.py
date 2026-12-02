"""Prompt token reductions of 2026-12-02 keep every piece of evidence the agents had.

1. The five debaters (Bull, Bear, Aggressive, Conservative, Neutral) state the analyst reports that were not
   produced once, in one marker line, instead of one marker per report. A produced report keeps its labelled line
   unchanged, so a four-analyst run's prompts are unchanged; the absence is still never shown as an empty finding
   (#1176).
2. The Market Analyst prompt no longer asks for get_verified_market_snapshot a second time "before writing the
   final report" (it is already one of the three parallel first-round calls), drops a stale example naming an
   indicator it is not offered, merges two copies of the selection rule, and asks the report not to restate the
   indicator definitions. The catalogue, the source-of-truth rule, the detail level and the table are kept.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from tradingagents.agents.analysts import market_analyst
from tradingagents.agents.context import analyst_reports_section, report_or_absent
from tradingagents.agents.researchers.bear_researcher import create_bear_researcher
from tradingagents.agents.researchers.bull_researcher import create_bull_researcher
from tradingagents.agents.risk_mgmt.aggressive_debator import create_aggressive_debator
from tradingagents.agents.risk_mgmt.conservative_debator import create_conservative_debator
from tradingagents.agents.risk_mgmt.neutral_debator import create_neutral_debator

MARKET = "MARKET-REPORT close 210.96, 50 SMA 222.39"
FULL = {"market_report": MARKET, "sentiment_report": "SENTIMENT-REPORT", "news_report": "NEWS-REPORT",
        "fundamentals_report": "FUNDAMENTALS-REPORT"}
MARKET_ONLY = {"market_report": MARKET, "sentiment_report": "", "news_report": "  ", "fundamentals_report": ""}
INV = {"history": "", "bull_history": "", "bear_history": "", "current_response": "", "count": 0}
RISK = {"history": "", "aggressive_history": "", "conservative_history": "", "neutral_history": "",
        "latest_speaker": "", "current_aggressive_response": "", "current_conservative_response": "",
        "current_neutral_response": "", "count": 0}
# (factory, label of each report in that prompt, as before this change)
RESEARCH_LABELS = ("Market research report", "Social media sentiment report", "Latest world affairs news",
                   "Company fundamentals report")
RISK_LABELS = ("Market Research Report", "Social Media Sentiment Report", "Latest World Affairs Report",
               "Company Fundamentals Report")
DEBATERS = {
    "bull": (create_bull_researcher, RESEARCH_LABELS),
    "bear": (create_bear_researcher, RESEARCH_LABELS),
    "aggressive": (create_aggressive_debator, RISK_LABELS),
    "conservative": (create_conservative_debator, RISK_LABELS),
    "neutral": (create_neutral_debator, RISK_LABELS),
}


def _prompt(name: str, reports: dict) -> str:
    factory, _ = DEBATERS[name]
    seen = []
    llm = MagicMock()
    llm.invoke.side_effect = lambda p: seen.append(p) or MagicMock(content="argument")
    state = {"company_of_interest": "NVDA", "asset_type": "stock", "trade_date": "2026-10-23",
             "trader_investment_plan": "**Action**: Hold", "investment_debate_state": dict(INV),
             "risk_debate_state": dict(RISK), **reports}
    factory(llm)(state)
    return seen[0]


# ------------------------------------------------------------------ the helper
@pytest.mark.unit
def test_produced_reports_keep_their_labelled_line_exactly():
    section = analyst_reports_section([("Market research report", " m \n", "market"),
                                       ("Latest world affairs news", "n", "news")])
    # The same text the prompts held before: "Label: <report_or_absent(text)>" per line.
    assert section == f"Market research report: {report_or_absent(' m ', 'market')}\nLatest world affairs news: n"


@pytest.mark.unit
def test_one_absent_report_uses_the_existing_marker():
    section = analyst_reports_section([("Market research report", "m", "market"),
                                       ("Social media sentiment report", "", "sentiment")])
    assert section.splitlines() == ["Market research report: m", report_or_absent("", "sentiment")]


@pytest.mark.unit
def test_several_absent_reports_are_named_once_and_never_as_empty_findings():
    section = analyst_reports_section([("A", "m", "market"), ("B", "", "sentiment"), ("C", None, "news"),
                                       ("D", "   ", "fundamentals")])
    lines = section.splitlines()
    assert lines[0] == "A: m"
    assert lines[1:] == ["(No sentiment, news or fundamentals report in this run: "
                         "they are not available, not empty findings.)"]


@pytest.mark.unit
def test_nothing_produced_still_names_every_report():
    section = analyst_reports_section([("A", "", "market"), ("B", "", "news")])
    assert section == "(No market or news report in this run: they are not available, not empty findings.)"


# ------------------------------------------------------------------ the five debaters
@pytest.mark.unit
@pytest.mark.parametrize("name", list(DEBATERS))
def test_four_analyst_prompts_carry_every_report_with_its_label(name):
    prompt = _prompt(name, FULL)
    labels = DEBATERS[name][1]
    for label, key in zip(labels, ("market_report", "sentiment_report", "news_report", "fundamentals_report"), strict=True):
        assert prompt.count(f"{label}: {FULL[key]}\n") == 1, label
    assert "not available" not in prompt


@pytest.mark.unit
@pytest.mark.parametrize("name", list(DEBATERS))
def test_market_only_prompts_state_the_absence_once(name):
    prompt = _prompt(name, MARKET_ONLY)
    assert prompt.count(MARKET) == 1
    assert prompt.count("(No sentiment, news or fundamentals report in this run: "
                        "they are not available, not empty findings.)") == 1
    # No per-report markers and no blank labelled lines left behind.
    assert "it is not available, not an empty finding" not in prompt
    for label in DEBATERS[name][1][1:]:
        assert f"{label}:" not in prompt


@pytest.mark.unit
def test_crypto_keeps_the_crypto_fundamentals_label():
    factory, _ = DEBATERS["bull"]
    seen = []
    llm = MagicMock()
    llm.invoke.side_effect = lambda p: seen.append(p) or MagicMock(content="x")
    factory(llm)({"company_of_interest": "BTC-USD", "asset_type": "crypto", "investment_debate_state": dict(INV),
                  **FULL})
    assert "Asset fundamentals report (may be unavailable for crypto): FUNDAMENTALS-REPORT" in seen[0]


# ------------------------------------------------------------------ the market analyst prompt
def _market_system_prompt() -> str:
    captured = {}

    def fake_take_turn(prompt, _llm, tools, messages, **_kw):
        captured["text"] = prompt.format_messages(messages=messages)[0].content
        return MagicMock(content="", tool_calls=[]), ""

    original = market_analyst.take_turn
    market_analyst.take_turn = fake_take_turn
    try:
        market_analyst.create_market_analyst(MagicMock())(
            {"trade_date": "2026-10-23", "company_of_interest": "NVDA", "messages": [("human", "NVDA")]})
    finally:
        market_analyst.take_turn = original
    return captured["text"]


@pytest.mark.unit
def test_market_prompt_requests_the_snapshot_once_in_the_parallel_round():
    prompt = _market_system_prompt()
    assert "Before writing the final report, call get_verified_market_snapshot" not in prompt
    assert "request all three tools together as parallel tool calls" in prompt
    assert "Make a further tool call only if a request fails or returns incomplete data." in prompt
    assert "Treat the get_verified_market_snapshot result as the source of truth" in prompt
    assert "flag the discrepancy rather than inventing a reconciled number" in prompt


@pytest.mark.unit
def test_market_prompt_keeps_catalogue_detail_and_table():
    prompt = _market_system_prompt()
    for name in ("close_50_sma", "close_200_sma", "close_10_ema", "macd", "macds", "macdh", "rsi", "boll",
                 "boll_ub", "boll_lb", "atr", "vwma"):
        assert f"- {name}: " in prompt, name
    assert "up to **4 indicators**" in prompt
    assert "Write a very detailed and nuanced report" in prompt
    assert "append a Markdown table at the end of the report" in prompt
    assert "stochrsi" not in prompt  # not offered, so not an example
    assert prompt.count("complementary") == 2  # the goal line and one selection rule, not three
