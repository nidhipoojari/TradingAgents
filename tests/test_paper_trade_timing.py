"""F1 paper-trade timing: analysis start -> analysis done -> approved order sent -> Alpaca acknowledgement.

The four UTC timestamps and four durations are written on the order's ``submitted`` ledger line beside its
run ID, and shown in the Paper trade tab. Measurement only: every safeguard still decides as before, nothing
extra is sent, and nothing reaches the network (a fake Alpaca client stands in).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.test_alpaca_paper import FakeData, FakeTrading, _no_alpaca_sdk  # noqa: F401
from tests.test_dashboard_logic import LIMITS, TODAY, _result
from tradingagents.dashboard import trade
from tradingagents.execution import alpaca_paper as ap, trade_timing
from tradingagents.execution.identity import _issue
from tradingagents.execution.order_policy import OrderRejected

T0 = datetime(2026, 11, 21, 15, 0, 0, tzinfo=UTC)
WINDOW = {"analysis_started_at": "2026-11-21T15:00:00.000+00:00",
          "analysis_completed_at": "2026-11-21T15:00:27.400+00:00"}


@pytest.fixture
def tester():
    return _issue("tester", "password")


@pytest.fixture
def clock(monkeypatch):
    """The broker's two readings: handed to Alpaca at T0+95 s, acknowledged 0.234 s later."""
    readings = iter([T0 + timedelta(seconds=95), T0 + timedelta(seconds=95.234)])
    calls = []

    def now():
        calls.append(1)
        return next(readings)

    monkeypatch.setattr(trade_timing, "utc_now", now)
    return calls


def _broker(tmp_path, **trading):
    return ap.AlpacaPaperBroker(FakeTrading(**trading), FakeData(price=100.0),
                                ledger=ap.OrderLedger.for_results_dir(tmp_path))


def _submit(tmp_path, tester, broker=None, **kwargs):
    broker = broker or _broker(tmp_path)
    result = _result("Buy")
    panel = trade.load_panel(result, broker, LIMITS, today=TODAY)
    receipt = trade.submit(panel, result, broker, 2, confirmed=True, identity=tester, today=TODAY,
                           order_type="limit", limit_price=100.0, **kwargs)
    return broker, result, panel, receipt


def _events(broker):
    return [e["event"] for e in broker.ledger.entries()]


# ------------------------------------------------------------------ the measurements
@pytest.mark.unit
def test_four_durations_from_four_timestamps():
    record = trade_timing.measurements(WINDOW, T0 + timedelta(seconds=95), T0 + timedelta(seconds=95.234))
    assert record["analysis_started_at"] == "2026-11-21T15:00:00.000+00:00"
    assert record["analysis_completed_at"] == "2026-11-21T15:00:27.400+00:00"
    assert record["order_submitted_at"] == "2026-11-21T15:01:35.000+00:00"
    assert record["broker_acknowledged_at"] == "2026-11-21T15:01:35.234+00:00"
    assert record["analysis_seconds"] == 27.4
    assert record["review_seconds"] == 67.6
    assert record["broker_ack_latency_seconds"] == 0.234
    assert record["total_seconds"] == 95.234
    assert record["total_seconds"] == pytest.approx(
        record["analysis_seconds"] + record["review_seconds"] + record["broker_ack_latency_seconds"])


@pytest.mark.unit
def test_analysis_window_reads_the_jobs_wall_clock():
    window = trade_timing.analysis_window(T0.timestamp(), T0.timestamp() + 27.4)
    assert window == WINDOW
    assert trade_timing.analysis_window(T0.timestamp(), None)["analysis_completed_at"] is None


@pytest.mark.unit
@pytest.mark.parametrize("window", [None, {}, "not a mapping", {"analysis_started_at": "yesterday"},
                                    {"analysis_started_at": "2026-11-21T15:00:00"}])   # naive: no zone
def test_a_missing_or_unreadable_analysis_time_is_none_never_a_guess(window):
    record = trade_timing.measurements(window, T0, T0 + timedelta(seconds=0.5))
    assert record["analysis_started_at"] is None
    assert record["analysis_seconds"] is None and record["total_seconds"] is None
    assert record["broker_ack_latency_seconds"] == 0.5


@pytest.mark.unit
def test_a_backward_clock_step_gives_none_not_a_negative_duration():
    window = {**WINDOW, "analysis_completed_at": "2026-11-21T15:05:00.000+00:00"}   # after the order
    record = trade_timing.measurements(window, T0 + timedelta(seconds=95), T0 + timedelta(seconds=95.2))
    assert record["review_seconds"] is None
    assert record["analysis_seconds"] == 300.0 and record["broker_ack_latency_seconds"] == 0.2


# ------------------------------------------------------------------ persisted with the run ID
@pytest.mark.unit
def test_the_submitted_line_carries_the_timing_with_the_run_id(tmp_path, tester, clock):
    broker, result, _, receipt = _submit(tmp_path, tester, analysis_timing=WINDOW)

    assert _events(broker) == ["approved", "submitted"]      # no new event type, one order
    approved, submitted = broker.ledger.entries()
    assert "timing" not in approved
    assert submitted["run_id"] == result.run_id and submitted["order_id"] == receipt.order_id
    timing = submitted["timing"]
    assert timing["analysis_seconds"] == 27.4 and timing["review_seconds"] == 67.6
    assert timing["broker_ack_latency_seconds"] == 0.234 and timing["total_seconds"] == 95.234
    assert len(broker.trading.submitted) == 1


@pytest.mark.unit
def test_the_reloaded_panel_returns_the_timed_line_for_display(tmp_path, tester, clock):
    broker, result, _, _ = _submit(tmp_path, tester, analysis_timing=WINDOW)
    reloaded = trade.load_panel(result, broker, LIMITS, today=TODAY)   # the page after st.rerun()
    assert trade.timing_rows(reloaded.already_submitted) == [
        ("Analysis duration", "27.4 s"),
        ("Human review and approval", "67.6 s"),
        ("Alpaca acknowledgement latency", "234 ms"),
        ("Total, analysis start to acknowledgement", "95.2 s"),
    ]


@pytest.mark.unit
def test_without_an_analysis_window_the_order_is_still_timed_at_the_broker(tmp_path, tester, clock):
    broker, *_ = _submit(tmp_path, tester)
    timing = broker.ledger.entries()[-1]["timing"]
    assert timing["broker_ack_latency_seconds"] == 0.234
    assert timing["analysis_seconds"] is None and timing["total_seconds"] is None


@pytest.mark.unit
def test_a_malformed_window_cannot_lose_the_submitted_line(tmp_path, tester, clock):
    broker, *_ = _submit(tmp_path, tester, analysis_timing="garbage")
    assert _events(broker) == ["approved", "submitted"]
    assert broker.ledger.entries()[-1]["timing"]["broker_ack_latency_seconds"] == 0.234


@pytest.mark.unit
def test_an_order_placed_before_timing_existed_shows_no_timing():
    assert trade.timing_rows({"event": "submitted", "order_id": "o-1"}) == []
    assert trade.timing_rows(None) == []


# ------------------------------------------------------------------ the safeguards decide as before
@pytest.mark.unit
def test_one_order_per_run_a_repeat_adds_no_line_and_no_timing(tmp_path, tester, clock):
    broker, result, panel, _ = _submit(tmp_path, tester, analysis_timing=WINDOW)
    again = trade.submit(panel, result, broker, 2, confirmed=True, identity=tester, today=TODAY,
                         order_type="limit", limit_price=100.0, analysis_timing=WINDOW)
    assert again.duplicate
    assert _events(broker) == ["approved", "submitted"] and len(broker.trading.submitted) == 1
    assert len(clock) == 2     # the clock was read only around the one real send


@pytest.mark.unit
def test_an_unapproved_order_is_refused_and_untimed(tmp_path, tester, clock):
    broker = _broker(tmp_path)
    result = _result("Buy")
    panel = trade.load_panel(result, broker, LIMITS, today=TODAY)
    with pytest.raises(OrderRejected, match="approval"):
        trade.submit(panel, result, broker, 2, confirmed=False, identity=tester, today=TODAY,
                     order_type="limit", limit_price=100.0, analysis_timing=WINDOW)
    assert broker.trading.submitted == [] and broker.ledger.entries() == [] and clock == []


@pytest.mark.unit
def test_a_stale_analysis_still_needs_acknowledging(tmp_path, tester, clock):
    broker = _broker(tmp_path)
    result = _result("Buy", trade_date="2026-10-01")
    panel = trade.load_panel(result, broker, LIMITS, today=TODAY)
    with pytest.raises(OrderRejected):
        trade.submit(panel, result, broker, 1, confirmed=True, identity=tester, today=TODAY,
                     order_type="limit", limit_price=100.0, analysis_timing=WINDOW)
    assert broker.trading.submitted == [] and clock == []


@pytest.mark.unit
def test_an_order_over_the_limit_is_still_refused(tmp_path, tester, clock):
    broker = _broker(tmp_path)
    result = _result("Buy")
    panel = trade.load_panel(result, broker, LIMITS, today=TODAY)
    with pytest.raises(OrderRejected):
        trade.submit(panel, result, broker, 50, confirmed=True, identity=tester, today=TODAY,   # $5,000 > $1,000
                     order_type="limit", limit_price=100.0, analysis_timing=WINDOW)
    assert broker.trading.submitted == [] and clock == []


@pytest.mark.unit
def test_a_refused_submission_is_recorded_as_failed_without_timing(tmp_path, tester, clock):
    broker = _broker(tmp_path)

    def refuse(order_data):
        raise RuntimeError("insufficient qty")

    broker.trading.submit_order = refuse
    with pytest.raises(ap.SubmissionFailed):
        _submit(tmp_path, tester, broker=broker, analysis_timing=WINDOW)
    assert _events(broker) == ["approved", "failed"]
    assert all("timing" not in e for e in broker.ledger.entries())


# ------------------------------------------------------------------ the page
@pytest.mark.unit
def test_the_paper_trade_tab_shows_the_timing(monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    entry = {"run_id": "20261121-101500-ab12cd34", "event": "submitted",
             "timing": trade_timing.measurements(WINDOW, T0 + timedelta(seconds=95),
                                                 T0 + timedelta(seconds=95.234))}

    def page(entry):
        from tradingagents.dashboard.app import _show_trade_timing

        _show_trade_timing(entry)

    shown = AppTest.from_function(page, args=(entry,), default_timeout=30).run()
    assert not shown.exception
    assert [(m.label, m.value) for m in shown.metric] == [
        ("Analysis duration", "27.4 s"), ("Human review and approval", "67.6 s"),
        ("Alpaca acknowledgement latency", "234 ms"), ("Total, analysis start to acknowledgement", "95.2 s")]
    caption = shown.caption[0].value
    assert "2026-11-21T15:01:35.234+00:00" in caption and "20261121-101500-ab12cd34" in caption


@pytest.mark.unit
@pytest.mark.parametrize("seconds, text", [(0.234, "234 ms"), (27.4, "27.4 s"), (119.9, "119.9 s"),
                                           (754.2, "12 min 34 s"), (None, "n/a")])
def test_duration_text(seconds, text):
    assert trade._duration_text(seconds) == text
