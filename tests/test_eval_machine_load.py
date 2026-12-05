"""The benchmark records how busy the computer was, so a slow run can be explained instead of guessed at."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "phase2_eval_under_test", Path(__file__).resolve().parents[1] / "scripts" / "phase2_eval.py")
phase2_eval = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(phase2_eval)


@pytest.mark.unit
def test_machine_load_reads_this_computer():
    load = phase2_eval.machine_load()
    if hasattr(os, "getloadavg"):
        assert load["load_1m"] >= 0
    else:                                              # Windows: there is no load average to read
        assert load["load_1m"] is None
    assert load["cpus"] >= 1
    assert load["mem_available_gb"] is None or load["mem_available_gb"] > 0


@pytest.mark.unit
def test_without_a_load_average_the_benchmark_does_not_wait(monkeypatch, capsys):
    monkeypatch.delattr(phase2_eval.os, "getloadavg", raising=False)
    monkeypatch.setattr(phase2_eval.time, "sleep", lambda _s: pytest.fail("must not wait"))
    load, waited = phase2_eval.wait_until_idle(1.0)
    assert load["load_1m"] is None and waited == 0.0
    assert "no load average" in capsys.readouterr().out


@pytest.mark.unit
def test_load_columns_report_stalls_during_the_run():
    before = {"load_1m": 3.5, "mem_available_gb": 2.0, "cpu_stall_total": 10.0, "mem_stall_total": None}
    after = {"load_1m": 4.0, "mem_available_gb": 1.5, "cpu_stall_total": 12.25, "mem_stall_total": None}
    cols = phase2_eval.load_columns(before, after, 7.0)
    assert cols == {"load_1m_before": 3.5, "mem_available_gb_before": 2.0, "idle_wait_seconds": 7.0,
                    "cpu_stall_seconds_during": 2.25, "mem_stall_seconds_during": None}


@pytest.mark.unit
def test_wait_until_idle_waits_for_the_load_to_drop_and_gives_up_at_the_limit(monkeypatch):
    loads = iter([5.0, 4.0, 0.5])
    monkeypatch.setattr(phase2_eval, "machine_load", lambda: {"load_1m": next(loads), "mem_available_gb": 1})
    monkeypatch.setattr(phase2_eval.time, "sleep", lambda _s: None)
    load, _ = phase2_eval.wait_until_idle(1.0)
    assert load["load_1m"] == 0.5
    monkeypatch.setattr(phase2_eval, "machine_load", lambda: {"load_1m": 9.0, "mem_available_gb": 1})
    load, _ = phase2_eval.wait_until_idle(1.0, limit=0.0)
    assert load["load_1m"] == 9.0                      # never waits forever
