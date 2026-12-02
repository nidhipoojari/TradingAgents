"""F1: end-to-end timing of one paper trade, from analysis start to Alpaca's acknowledgement.

Four UTC timestamps, all taken on this machine's clock (never Alpaca's, so no cross-clock skew):

- ``analysis_started_at``: the person pressed Run (the dashboard job started; worker start-up included);
- ``analysis_completed_at``: the job received the finished analysis;
- ``order_submitted_at``: the human-approved order, having passed every check, was handed to Alpaca;
- ``broker_acknowledged_at``: Alpaca's response accepting it was received.

and four durations in seconds derived from them:

- ``analysis_seconds``           = completed - started
- ``review_seconds``             = submitted - completed  (the person reading, sizing and approving, plus the
  broker's sub-second re-checks just before sending)
- ``broker_ack_latency_seconds`` = acknowledged - submitted  (one Alpaca round trip)
- ``total_seconds``              = acknowledged - started  (the sum of the three)

Measurement only: nothing here is read by any order check. A missing or unreadable timestamp leaves the
durations that need it as ``None``; a negative duration (the system clock stepped back) is also ``None``,
never a made-up value. The record is written on the order's ``submitted`` line of ``paper_orders.jsonl``,
beside its ``run_id`` (see AlpacaPaperBroker.submit).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

TIMING_SCHEMA = 1
TIMESTAMPS = ("analysis_started_at", "analysis_completed_at", "order_submitted_at", "broker_acknowledged_at")
DURATIONS = {
    "analysis_seconds": ("analysis_started_at", "analysis_completed_at"),
    "review_seconds": ("analysis_completed_at", "order_submitted_at"),
    "broker_ack_latency_seconds": ("order_submitted_at", "broker_acknowledged_at"),
    "total_seconds": ("analysis_started_at", "broker_acknowledged_at"),
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def stamp(moment: datetime | float | None) -> str | None:
    """An aware datetime or a ``time.time()`` value as UTC ISO 8601 with milliseconds; None stays None."""
    if moment is None:
        return None
    if isinstance(moment, int | float):
        moment = datetime.fromtimestamp(moment, UTC)
    if moment.tzinfo is None:
        raise ValueError("a naive datetime has no time zone; pass an aware UTC datetime")
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


def _parse(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def analysis_window(started_at: float | None, completed_at: float | None) -> dict[str, str | None]:
    """The dashboard job's start and finish (``time.time()`` values) as the record's first two timestamps."""
    return {"analysis_started_at": stamp(started_at), "analysis_completed_at": stamp(completed_at)}


def measurements(analysis: Mapping[str, Any] | None, order_submitted_at: datetime,
                 broker_acknowledged_at: datetime) -> dict[str, Any]:
    """The full timing record for one acknowledged order. ``analysis`` comes from ``analysis_window``;
    anything else in it is ignored, and an unreadable timestamp is recorded as None. Never raises for bad
    ``analysis`` input: it runs after Alpaca accepted the order, when the ``submitted`` line must still be written."""
    analysis = analysis if isinstance(analysis, Mapping) else {}
    record: dict[str, Any] = {"schema": TIMING_SCHEMA, "clock": "local UTC"}
    for name in TIMESTAMPS[:2]:
        parsed = _parse(analysis.get(name))
        record[name] = stamp(parsed) if parsed is not None else None
    record["order_submitted_at"] = stamp(order_submitted_at)
    record["broker_acknowledged_at"] = stamp(broker_acknowledged_at)
    for name, (start, end) in DURATIONS.items():
        a, b = _parse(record[start]), _parse(record[end])
        seconds = (b - a).total_seconds() if a is not None and b is not None else None
        record[name] = round(seconds, 3) if seconds is not None and seconds >= 0 else None
    return record
