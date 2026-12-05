"""Offline fakes installed inside an analysis worker process (tests only).

The worker is a spawned child: monkeypatches made in the test process do not reach
it, so a test passes ``setup="tests.worker_fakes:<function>"`` and the child calls it
before taking its request. Every function makes the child fully offline: scripted
models, offline vendors, and a stand-in Langfuse.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import types

# Module level, not inside _scripted: with_fallbacks (E1 with a backup model) evaluates the
# ``-> Runnable`` annotation of bind_tools, and Python 3.14 resolves it in these globals.
from langchain_core.runnables import Runnable


def _offline_vendors() -> None:
    import pandas as pd
    from langchain_core.callbacks import BaseCallbackHandler

    from tradingagents.agents import context
    from tradingagents.agents.analysts import sentiment_analyst
    from tradingagents.dataflows import router
    from tradingagents.dataflows.vendors.yahoo import market as yahoo_market, snapshot

    for method, vendors in router.VENDOR_METHODS.items():
        for vendor in vendors:
            vendors[vendor] = lambda *a, _m=method, **k: f"{_m} data"
    prices = pd.DataFrame({"Date": pd.bdate_range(end="2026-01-09", periods=60), "Open": 100.0, "High": 101.0,
                           "Low": 99.0, "Close": 100.5, "Volume": 1_000_000})
    snapshot.load_ohlcv = lambda *a, **k: prices.copy()
    sentiment_analyst.fetch_stocktwits_messages = lambda *a, **k: "no posts"
    sentiment_analyst.fetch_reddit_posts = lambda *a, **k: "no posts"
    yahoo_market.yf.Ticker = lambda s: type("T", (), {"info": {"longName": "NVIDIA"}})()
    context._identity.cache_clear()

    class Handler(BaseCallbackHandler):
        pass

    class Client:
        def flush(self):
            pass

    langfuse = types.ModuleType("langfuse")
    langfuse.__path__ = []
    langfuse.get_client = Client
    langchain = types.ModuleType("langfuse.langchain")
    langchain.CallbackHandler = Handler
    sys.modules["langfuse"], sys.modules["langfuse.langchain"] = langfuse, langchain


def _models(model) -> None:
    from tests.test_graph_end_to_end import _Client
    from tradingagents import e1_routing

    e1_routing.create_tier_client = lambda cfg, tier, **k: _Client(
        model.model_copy(update={"callbacks": k.get("callbacks")}))


def _scripted(**fields):
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    from tests.test_graph_end_to_end import ScriptedModel

    block_market = fields.pop("block_market", False)
    slow = fields.pop("slow", 0.0)

    class Model(ScriptedModel):
        model_name: str = "gemini-test"

        def bind_tools(self, tools, **kwargs) -> Runnable:
            return super().bind_tools(tools, **kwargs)

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if block_market and "get_stock_data" in {t.name for t in self.tools}:
                with open(os.environ["WORKER_FAKE_MARKER"], "a") as marker:
                    marker.write("blocked\n")
                threading.Event().wait()              # a provider call that never returns
            if slow:
                time.sleep(slow)
            message = super()._generate(messages, stop, run_manager, **kwargs).generations[0].message
            return ChatResult(generations=[ChatGeneration(message=AIMessage(
                content=message.content, tool_calls=message.tool_calls,
                usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}))])

    return Model(**fields)


def scripted() -> None:
    _offline_vendors()
    _models(_scripted())


def slow_calls() -> None:
    _offline_vendors()
    _models(_scripted(slow=0.3))


def hung_market_call() -> None:
    _offline_vendors()
    _models(_scripted(block_market=True))


SLOW_STARTUP_SECONDS = 4.0


def slow_start_hung_market_call() -> None:
    """A worker that takes 4 s to start (as a cold one can under load), then hangs in its first call."""
    time.sleep(SLOW_STARTUP_SECONDS)
    hung_market_call()


# ------------------------------------------------------------------ start-up and watchdog faults
def hang_at_startup() -> None:
    threading.Event().wait()                    # never reports ready


def hang_first_startup() -> None:
    """Hang the first worker; let replacements start."""
    marker = os.environ["WORKER_FAKE_MARKER"]
    try:
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        scripted()
        return

    with os.fdopen(fd, "w") as handle:
        handle.write("hung once\n")
    threading.Event().wait()


def crash_at_startup() -> None:
    raise RuntimeError("simulated import failure")


def _stop_whole_process() -> None:
    """Stop every thread of this process, the heartbeat included, as a real freeze does.

    POSIX: SIGSTOP. Windows has no SIGSTOP; NtSuspendProcess on the current-process handle (-1)
    suspends all of its threads the same way, and the parent's watchdog can still terminate it."""
    if sys.platform == "win32":
        import ctypes

        ctypes.WinDLL("ntdll").NtSuspendProcess(ctypes.c_void_p(-1))
    else:
        import signal

        os.kill(os.getpid(), signal.SIGSTOP)


def freeze_during_call() -> None:
    """The whole process stops (no heartbeat) inside the market analyst's first call."""
    _offline_vendors()
    model = _scripted()

    class Freezing(type(model)):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            if "get_stock_data" in {t.name for t in self.tools}:
                _stop_whole_process()
            return super()._generate(messages, stop, run_manager, **kwargs)

    _models(Freezing())


def slow_langfuse_hung_call() -> None:
    """A hung model call, and a Langfuse whose flush takes far longer than any bound."""
    hung_market_call()

    class SlowClient:
        def flush(self):
            time.sleep(600)

    sys.modules["langfuse"].get_client = SlowClient


def record_startup_side_effects() -> None:
    """Counts model clients built and Langfuse clients made, to show start-up makes neither."""
    from tradingagents import e1_routing

    marker = os.environ["WORKER_FAKE_MARKER"]
    _offline_vendors()

    def note(what):
        with open(marker, "a") as handle:
            handle.write(what + "\n")

    real_get_client = sys.modules["langfuse"].get_client
    sys.modules["langfuse"].get_client = lambda: note("langfuse client") or real_get_client()
    model = _scripted()
    e1_routing.create_tier_client = lambda cfg, tier, **k: note(f"model client {tier}") or __import__(
        "tests.test_graph_end_to_end", fromlist=["_Client"])._Client(
        model.model_copy(update={"callbacks": k.get("callbacks")}))


# ------------------------------------------------------------------ provider failures (failed-run records)
_CALLS = {"n": 0}


def _after_two_calls(action):
    """Scripted models whose first two calls succeed; every later call runs ``action``."""
    _offline_vendors()
    model = _scripted()

    class Failing(type(model)):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            _CALLS["n"] += 1
            if _CALLS["n"] > 2:
                action()
            return super()._generate(messages, stop, run_manager, **kwargs)

    _models(Failing())


def _unavailable():
    raise RuntimeError("503 UNAVAILABLE: This model is currently experiencing high demand.")


def fail_after_two_calls() -> None:
    """As the live incident: two successful calls, then the provider answers 503 to everything."""
    _after_two_calls(_unavailable)


def config_error_after_two_calls() -> None:
    """A configuration problem found mid-run (as e1_routing raises for an unusable backup provider)."""
    def refuse():
        from tradingagents.e1_routing import FallbackConfigError

        raise FallbackConfigError("quick backup 'claude-x' runs on anthropic, but ANTHROPIC_API_KEY is not set")

    _after_two_calls(refuse)


def value_error_after_two_calls() -> None:
    """A ValueError raised inside the run, after validation: a run failure, not a bad request."""
    def refuse():
        raise ValueError("unexpected value inside the run")

    _after_two_calls(refuse)


def die_after_two_calls() -> None:
    """The worker process itself dies inside its third model call."""
    _after_two_calls(lambda: os._exit(3))


def freeze_after_two_calls() -> None:
    """The whole worker stops (no messages, no heartbeat) inside its third model call: the parent
    has only what the worker sent before, including its last checkpoint."""
    def freeze():
        _stop_whole_process()
        # A self-sent SIGSTOP can let the sending thread run on briefly (seen under WSL2): block too,
        # so this call can never complete and report back, as in a real freeze.
        threading.Event().wait()

    _after_two_calls(freeze)


# ------------------------------------------------------------------ latency replay (benchmarks)
def _replay_maybe_fail(settings, role, state, lock):
    """Simulate provider hangs and configured 503 failures."""
    behaviour = settings.get(role, "ok")
    if behaviour == "hang":
        threading.Event().wait()
    if behaviour != "503":
        return

    with lock:
        failures = state.setdefault(f"{role}_failures", 0)
        limit = settings.get(f"{role}_fail_calls")
        failing = limit is None or failures < int(limit)
        if failing:
            state[f"{role}_failures"] = failures + 1

    if failing:
        time.sleep(float(settings.get(f"{role}_fail_seconds", 0)))
        raise RuntimeError("503 UNAVAILABLE: model overloaded (replay)")


def _replay_response(messages, tools, settings, args, text):
    """Return a scripted tool call or final answer."""
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    usage = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}
    rounds = int(settings.get("market_tool_rounds", 1))
    calls = []

    if tools:
        done = sum(1 for m in messages if getattr(m, "tool_calls", None))
        if done < rounds:
            selected = list(tools) if rounds == 1 else [tools[done % len(tools)]]
            calls = [
                {"name": t.name, "id": f"call_{done}_{n}",
                 "args": {k: v for k, v in args.items()
                          if k in t.tool_call_schema.model_json_schema()["properties"]}}
                for n, t in enumerate(selected)
            ]

    content = "" if calls else text
    message = AIMessage(content=content, tool_calls=calls, usage_metadata=usage)
    return ChatResult(generations=[ChatGeneration(message=message)])


def _replay_install_vendors(profile):
    """Install offline vendors with replayed data latency."""
    from tradingagents.dataflows import router

    _offline_vendors()

    def vendor(*args, _method="", **kwargs):
        time.sleep(float(profile().get("data_seconds_per_tool", 0)))
        return f"{_method} data"

    for method, vendors in router.VENDOR_METHODS.items():
        for name in list(vendors):
            vendors[name] = lambda *a, _m=method, **k: vendor(*a, _method=_m, **k)


def replay() -> None:
    """Install latency-replay models and offline vendors.

    REPLAY_PROFILE supplies latencies, market_tool_rounds, data_seconds_per_tool,
    main/backup behavior, failure durations, failure counts, and backup_name.
    Profiles load on first use so warm workers receive the current scenario.
    """
    import json

    from tests.test_graph_end_to_end import ARGS, TEXT, _Client
    from tradingagents import e1_routing

    loaded = {}
    state = {"i": 0}
    lock = threading.Lock()

    def profile():
        if not loaded:
            with open(os.environ["REPLAY_PROFILE"], encoding="utf-8") as handle:
                loaded.update(json.load(handle))
        return loaded

    _replay_install_vendors(profile)
    base = type(_scripted())

    class Replay(base):
        role: str = "main"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            settings = profile()
            latencies = settings["latencies"]
            _replay_maybe_fail(settings, self.role, state, lock)

            with lock:
                i = state["i"]
                state["i"] += 1

            time.sleep(latencies[min(i, len(latencies) - 1)])
            return _replay_response(messages, self.tools, settings, ARGS, TEXT)

    main = Replay(model_name="replay-main")
    backup = Replay(model_name="replay-backup", role="backup")

    def create_client(cfg, tier, **kwargs):
        backup_name = profile().get("backup_name", "replay-backup")
        selected = backup if cfg[f"{tier}_think_llm"] == backup_name else main
        return _Client(selected.model_copy(
            update={"callbacks": kwargs.get("callbacks")}))

    e1_routing.create_tier_client = create_client
