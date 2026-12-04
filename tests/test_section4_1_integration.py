"""Section 4.1: F1 (dashboard) and F2 (MCP) integrated with E1, E2 and E3, checked on their outputs.

tests/test_phase3_integration.py shows each interface completes a run with E1/E2/E3 on. These tests add
what it does not assert:

- F1 shows the run's E1 / E2 / E3 figures, and they equal the records the run saved (no figure is made up
  by the page);
- F2 get_run_metrics, over the MCP protocol, returns the same E1 / E2 / E3 / cost figures as the run's
  records, including a 100% E2 hit rate on a warm repeat;
- the CLI, F1 and F2 all reach ``service.run_analysis`` (inline) or ``worker.run_in_worker`` (the
  production default, whose child calls ``service.run_analysis``; tests/test_worker.py runs a real child).

Offline: scripted models (the main model always fails with 429, so E1's backup answers), offline vendors,
an offline Langfuse stand-in. No network, no model or broker call.
"""

from __future__ import annotations

import asyncio
import copy
import datetime
import json
import time
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from tests.test_graph_end_to_end import TRADE_DATE, _Client, offline  # noqa: F401
from tests.test_phase3_integration import Provider, phase2_on  # noqa: F401
from tradingagents import e1_routing, service, worker

PRICES = {"input_per_million_usd": 0.3, "output_per_million_usd": 2.5}
USAGE = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}


class Reporting(Provider):
    """A scripted model that reports its name and token usage on every call, as a real provider does
    (E3 prices a call by the model name it reports)."""

    model_name: str = "backup-model"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        message = super()._generate(messages, stop, run_manager, **kwargs).generations[0].message
        return ChatResult(generations=[ChatGeneration(message=AIMessage(
            content=message.content, tool_calls=message.tool_calls, usage_metadata=USAGE))])


class Broken(Reporting):
    def _generate(self, *a, **k):
        raise RuntimeError("429 RESOURCE_EXHAUSTED")


@pytest.fixture
def priced(phase2_on, monkeypatch):  # noqa: F811
    """phase2_on (E1 backups, E2 and E3 on; the main model always answers 429), with models that report
    tokens and a pricing file, so E3 computes a token count and an estimated cost."""
    pricing = phase2_on / "pricing.json"
    pricing.write_text(json.dumps(dict.fromkeys(("main-model", "backup-model"), PRICES)))
    monkeypatch.setenv("E3_PRICING_JSON", str(pricing))
    broken, backup = Broken(model_name="main-model"), Reporting()

    def create(cfg, tier, **kwargs):
        model = broken if cfg[f"{tier}_think_llm"] == "main-model" else backup
        return _Client(model.model_copy(update={"callbacks": kwargs.get("callbacks")}))

    monkeypatch.setattr(e1_routing, "create_tier_client", create)
    return phase2_on


def _summary(tmp_path, run_id):
    [path] = list((tmp_path / "e3").glob(f"*{run_id}_e3.json"))
    return json.loads(path.read_text())


def _record(tmp_path, run_id):
    from tradingagents import run_store

    return run_store.load(tmp_path / "results", run_id)


# ------------------------------------------------------------------ F1: what the page shows
def _run_page(monkeypatch):
    from streamlit.testing.v1 import AppTest

    from tradingagents.dashboard import trade
    from tradingagents.execution import alpaca_paper as ap

    for name in (*ap.KEY_ENVS, *ap.SECRET_ENVS):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TRADINGAGENTS_DASHBOARD_MAX_LLM_CALLS", "off")
    monkeypatch.setenv("TRADINGAGENTS_DASHBOARD_MAX_COST_USD", "off")
    page = AppTest.from_file(str(Path(trade.__file__).with_name("app.py")), default_timeout=30).run()
    next(t for t in page.text_input if t.label == "Ticker").input("NVDA")
    page.date_input[0].set_value(datetime.date.fromisoformat(TRADE_DATE))
    page.multiselect[0].set_value(["market"])
    next(b for b in page.button if b.label == "Run analysis").click()
    page.run()
    deadline = time.time() + 60
    while time.time() < deadline and not any(m.label == "Rating" for m in page.metric):
        time.sleep(0.2)
        page.run()
    assert not page.exception
    return page


@pytest.mark.unit
def test_f1_shows_the_e1_e2_e3_figures_the_run_recorded(priced, monkeypatch):
    pytest.importorskip("streamlit")
    from tradingagents.dashboard.app import cost_text, e2_metric_text

    page = _run_page(monkeypatch)
    usage = json.loads((priced / "results" / "NVDA" / TRADE_DATE / "token_usage.json").read_text())
    summary = _summary(priced, usage["run_id"])
    metrics = {m.label: m.value for m in page.metric}
    markdown = [m.value for m in page.markdown]

    # Token and E2 tiles equal the saved usage record.
    assert metrics["Tokens in"] == f"{usage['tokens_in']:,}" and usage["tokens_in"] > 0
    assert metrics["Tokens out"] == f"{usage['tokens_out']:,}"
    assert metrics["E2 cache hit rate"] == e2_metric_text(usage)
    assert usage["e2_cache"]["misses"] > 0                                 # a cold cache: real misses shown
    # E1: the main model failed every call, so the page reports backup calls (a count, not "none").
    [e1_line] = [m for m in markdown if m.startswith("**E1 backup-model switches this run:**")]
    backup_calls = int(e1_line.split("**")[-1].split()[0])
    assert backup_calls > 0
    # E3: the cost line is the estimate derived from the saved summary, and is a figure.
    expected_cost = service.e3_cost(summary)
    assert expected_cost["estimated_cost_usd"] is not None and expected_cost["estimated_cost_usd"] > 0
    assert cost_text(expected_cost) in markdown
    # E3 per agent: one table row per agent the summary attributed calls to, with its latency and tokens.
    [table] = page.dataframe
    frame = table.value
    assert set(frame["agent"]) == set(summary["per_agent"]) and "unattributed" not in set(frame["agent"])
    for _, row in frame.iterrows():
        recorded = summary["per_agent"][row["agent"]]
        assert row["llm_calls"] == recorded["llm_calls"]
        assert row["observed_llm_latency_ms"] == pytest.approx(recorded["observed_llm_latency_ms"])
        assert row["input_tokens_reported"] == recorded["input_tokens_reported"]


# ------------------------------------------------------------------ F2: get_run_metrics over MCP
@pytest.mark.unit
def test_f2_get_run_metrics_matches_the_records_of_a_cold_and_a_warm_run(priced):
    fastmcp = pytest.importorskip("fastmcp")
    from tradingagents import mcp_server

    async def go():
        async with fastmcp.Client(mcp_server.create_server()) as client:
            args = {"ticker": "NVDA", "trade_date": TRADE_DATE, "analysts": ["market"]}
            runs = [(await client.call_tool("analyze_stock", args)).data for _ in range(2)]
            got = [(await client.call_tool("get_run_metrics", {"run_id": r["run_id"]})).data for r in runs]
            return runs, got

    (cold, warm), (cold_m, warm_m) = asyncio.run(go())

    # E2: cold misses, warm repeat served entirely from the cache.
    assert cold_m["e2_cache"]["misses"] > 0
    assert warm_m["e2_cache"]["misses"] == 0 and warm_m["e2_cache"]["hits"] > 0
    assert warm_m["e2_cache"]["hit_rate_pct"] == 100
    for answer, metrics in ((cold, cold_m), (warm, warm_m)):
        summary = _summary(priced, answer["run_id"])
        record = _record(priced, answer["run_id"])
        assert metrics["run_id"] == answer["run_id"] and metrics["source"] == "mcp"
        assert metrics["status"] == "completed" and metrics["rating"] == answer["rating"]
        # E1: the main model failed, the backup answered; the events are the run's own.
        assert metrics["e1_routing"]["summary"]["backup_calls"] == answer["model_fallbacks"] > 0
        assert metrics["e1_routing"]["events"]
        # E3: calls, tokens and per-agent figures equal the saved E3 summary and run record.
        assert metrics["e3_usage"]["llm_calls"] == summary["observed_llm_calls"] == record["usage"]["llm_calls"]
        assert metrics["e3_usage"]["tokens_in"] == record["usage"]["tokens_in"]
        assert metrics["e3_usage"]["tokens_out"] == record["usage"]["tokens_out"]
        assert metrics["per_agent"] == summary["per_agent"]
        # Cost: an estimate from the summary, labelled as one; never billing.
        assert metrics["cost"]["estimated_cost_usd"] == service.e3_cost(summary)["estimated_cost_usd"] > 0
        assert metrics["cost"]["kind"] == "estimate" and metrics["cost"]["actual_billing"] is None
        assert metrics["timing"]["elapsed_seconds"] > 0


# ------------------------------------------------------------------ one shared execution path
def _spy(monkeypatch):
    calls = []
    real = service.run_analysis

    def spy(request, **kwargs):
        calls.append(request.source)
        return real(request, **kwargs)

    monkeypatch.setattr(service, "run_analysis", spy)
    return calls


@pytest.mark.unit
def test_f1_and_f2_reach_service_run_analysis(priced, monkeypatch):
    fastmcp = pytest.importorskip("fastmcp")
    from tradingagents import mcp_server
    from tradingagents.dashboard import jobs

    calls = _spy(monkeypatch)

    async def mcp_call():
        async with fastmcp.Client(mcp_server.create_server()) as client:
            return (await client.call_tool("analyze_stock", {"ticker": "NVDA", "trade_date": TRADE_DATE,
                                                             "analysts": ["market"]})).data

    answer = asyncio.run(mcp_call())
    assert answer["source"] == "mcp" and calls == ["mcp"]

    request = service.AnalysisRequest(ticker="NVDA", trade_date=TRADE_DATE, source="dashboard",
                                      analysts=("market",), config=service.config_for_source("dashboard"))
    job = jobs.start_job(request)                    # the dashboard's own entry point, default runner
    deadline = time.time() + 60
    while job.running and time.time() < deadline:
        time.sleep(0.1)
    assert job.status == "done" and job.result.source == "dashboard"
    assert calls == ["mcp", "dashboard"]


@pytest.mark.unit
def test_the_cli_reaches_service_run_analysis(priced, monkeypatch, tmp_path):
    import cli.display as display
    import cli.main as cli_main
    from cli import run as cli_run
    from cli.models import AnalystType

    calls = _spy(monkeypatch)
    buffer = display.MessageBuffer()
    monkeypatch.setattr(display, "message_buffer", buffer)
    monkeypatch.setattr(cli_run, "message_buffer", buffer)
    monkeypatch.setattr(cli_run, "create_layout", lambda: None)
    monkeypatch.setattr(cli_run, "update_display", lambda *a, **k: None)
    monkeypatch.setattr(cli_run, "Live", type("L", (), {"__init__": lambda s, *a, **k: None,
                                                  "__enter__": lambda s: s, "__exit__": lambda s, *a: False}))
    monkeypatch.setattr(cli_run, "get_user_selections", lambda flags=None: {
        "ticker": "NVDA", "analysis_date": TRADE_DATE, "analysts": [AnalystType.MARKET], "asset_type": "stock"})
    monkeypatch.setattr(cli_run, "_build_run_config", lambda s, c: copy.deepcopy(service.DEFAULT_CONFIG))
    monkeypatch.setattr(cli_main.typer, "prompt", lambda *a, **k: "N")
    monkeypatch.chdir(tmp_path)

    cli_run.run_analysis()

    assert calls == ["cli"]


@pytest.mark.unit
def test_f1_and_f2_use_the_worker_process_by_default(monkeypatch):
    """Production default: F1 and F2 run each analysis in a worker process (whose child calls
    service.run_analysis: tests/test_worker.py::test_a_worker_run_matches_the_in_process_service and
    ::test_the_mcp_tool_runs_in_a_worker_and_a_timeout_frees_the_server run a real child)."""
    monkeypatch.delenv(worker.WORKER_ENV, raising=False)
    assert worker.worker_mode() == "process" and worker.analysis_runner() is worker.run_in_worker
    monkeypatch.setenv(worker.WORKER_ENV, "inline")
    assert worker.analysis_runner() is service.run_analysis
