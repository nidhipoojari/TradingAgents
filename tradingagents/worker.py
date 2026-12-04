"""Phase 3: run an analysis in a separate process, so a cancelled run always releases its slot.

The shared service cancels cooperatively: no new step, model call or tool call
starts after a cancel, but a provider call already in flight cannot be
interrupted from Python (the agent nodes are synchronous, so neither asyncio
cancellation nor LangGraph can stop them), and the server's one analysis slot
stays taken until that call returns, which with a hung provider can take until
its request timeout (600 s by default for Gemini).

Here the analysis runs in a spawned child process. On cancel the parent first
asks the child to stop cooperatively (the usual path: the child finishes its
in-flight calls, saves its own E3 summary and exits). If it has not exited
within ``grace`` seconds, the parent terminates it: the OS reclaims its threads,
sockets and file locks, and the slot is released. Nothing in the server process
is touched by the cancelled run, so its state cannot be left half-updated.

Reliability:
- readiness: a worker reports "ready" (with its start-up time) once its imports
  are done and before it takes a request; the parent waits at most
  ``TRADINGAGENTS_WORKER_READY_TIMEOUT`` (default 60 s), replaces a worker that does
  not report, retries once, and logs every replacement;
- watchdog: during a run the child sends a heartbeat every second; a child silent for
  ``TRADINGAGENTS_WORKER_HEARTBEAT_TIMEOUT`` (default 30 s) is terminated;
- one warm worker is kept ready; a dead or unready spare is replaced on use.
Starting a worker imports code only: no model client is built and no API is
called until a request arrives.

What termination costs, and how it is recorded (E3):
- every model call's start and end is streamed to the parent as it happens, so
  completed calls keep their model, agent, latency and provider-reported tokens;
- a call in flight is abandoned, not undone: the provider may still bill it. It is
  recorded as incomplete (``complete: false``, no tokens: nothing is estimated);
- on cancel the child flushes Langfuse at once, within a bound, so the traces of
  completed calls are exported before any termination; the summary records
  whether that flush finished (``langfuse_flush``) and that the trace is incomplete.

Used by the dashboard and the MCP server. The CLI keeps the in-process service:
there Ctrl-C ends the whole process anyway.
``TRADINGAGENTS_ANALYSIS_WORKER=inline`` runs in-process instead (the test suite
does; worker tests use process mode with offline fakes installed in the child).

The child is started with the "spawn" method (forking a threaded server is
unsafe), which re-imports the parent's ``__main__`` module: a script that calls
``run_in_worker`` must keep its top-level code under ``if __name__ == "__main__":``.
The console scripts, ``python -m tradingagents.mcp_server`` and Streamlit's
runner all do.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import logging
import multiprocessing as mp
import os
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from tradingagents import service
from tradingagents.e3_cli_hook import bounded_flush

logger = logging.getLogger(__name__)

WORKER_ENV = "TRADINGAGENTS_ANALYSIS_WORKER"
GRACE_ENV = "TRADINGAGENTS_CANCEL_GRACE_SECONDS"
READY_ENV = "TRADINGAGENTS_WORKER_READY_TIMEOUT"
HEARTBEAT_ENV = "TRADINGAGENTS_WORKER_HEARTBEAT_TIMEOUT"
DEFAULT_GRACE_SECONDS = 10.0
DEFAULT_READY_SECONDS = 60.0
DEFAULT_HEARTBEAT_SECONDS = 30.0
HEARTBEAT_INTERVAL = 1.0
STEP_DEADLINE_SLACK = 2.0          # the parent acts on a step deadline this long after the child's guard would
_CTX = mp.get_context("spawn")      # never fork a threaded server process
_SHUTTING_DOWN = threading.Event()


class WorkerStartupError(RuntimeError):
    """No analysis worker became ready in time."""


STARTUP_CANCELLED = "start-up wait cancelled by the caller"


class WorkerStartupCancelled(RuntimeError):
    """The caller cancelled the request while its worker was still starting (nothing was run)."""


class WorkerUnresponsive(RuntimeError):
    """A worker stopped sending heartbeats during a run and was terminated."""


def _env_seconds(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name) or default)
    except ValueError:
        return default
    return value if value > 0 else default


def worker_mode() -> str:
    return "inline" if (os.environ.get(WORKER_ENV) or "process").strip().lower() == "inline" else "process"


def grace_seconds() -> float:
    return _env_seconds(GRACE_ENV, DEFAULT_GRACE_SECONDS)


@dataclass(frozen=True)
class PortableMessage:
    """What crosses the process boundary for an agent message: its kind, text and tool names."""

    kind: str
    content: str
    tool_calls: tuple = ()


def _portable_messages(messages) -> tuple:
    out = []
    for message in messages or ():
        content = getattr(message, "content", "")
        if isinstance(content, list):
            content = " ".join(c.get("text", "") if isinstance(c, dict) else str(c) for c in content)
        calls = tuple({"name": c.get("name") if isinstance(c, dict) else getattr(c, "name", "")}
                      for c in getattr(message, "tool_calls", None) or ())
        out.append(PortableMessage(type(message).__name__.removesuffix("Message"), str(content or "")[:2000], calls))
    return tuple(out)


# ------------------------------------------------------------------ the child
class _Sender:
    """Sends one message to the parent; thread-safe, and silent once the pipe is gone."""

    def __init__(self, conn):
        self.conn = conn
        self.lock = threading.Lock()

    def __call__(self, *payload):
        with self.lock, contextlib.suppress(BrokenPipeError, OSError):
            self.conn.send(payload)


def _child_startup(setup: str | None, send) -> bool:
    """Import everything the run needs (and the tests' offline fakes); report a failure and return False."""
    try:
        if setup:                               # tests: install offline fakes inside the child
            module, _, function = setup.partition(":")
            import importlib

            getattr(importlib.import_module(module), function)()
        from langchain_core.callbacks import BaseCallbackHandler  # noqa: F401 - the call recorder's base

        from tradingagents.graph import trading_graph  # noqa: F401 - warm the imports; builds no model
    except BaseException as exc:  # noqa: BLE001
        send("startup_error", f"{type(exc).__name__}: {exc}"[:500])
        return False
    return True


def _receive_request(conn):
    """The one request this worker runs, with the parent's environment adopted; None when there is none."""
    try:
        message = conn.recv()
    except (EOFError, OSError):             # a warm worker closed before it got a request
        return None
    if message[0] != "run":
        return None
    request, environment = message[1], message[2]
    if request.deadline is not None:        # the parent sent its elapsed time; count on this process's clock
        request = replace(request, deadline=request.deadline.adopted())
    # A warm worker was spawned before this request: adopt the parent's environment as
    # it is now (E3/Langfuse switches, keys, paths), so it matches a freshly spawned one.
    os.environ.clear()
    os.environ.update(environment)
    return request


def _call_recorder(child: _ChildRun):
    """A callback that streams each model call to the parent, so a terminated run can still be accounted for."""
    from langchain_core.callbacks import BaseCallbackHandler

    send = child.send

    class CallRecorder(BaseCallbackHandler):
        def _start(self, run_id, metadata, parent_run_id=None):
            meta = metadata or {}
            # The step key: a primary call and its E1 backup share their parent run (with_fallbacks).
            send("call_start", str(run_id), meta.get("langgraph_node") or "unattributed",
                 meta.get("ls_model_name") or "unknown", time.time(), str(parent_run_id or run_id))

        def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kwargs):
            self._start(run_id, metadata, kwargs.get("parent_run_id"))

        def on_llm_start(self, serialized, prompts, *, run_id, metadata=None, **kwargs):
            self._start(run_id, metadata, kwargs.get("parent_run_id"))

        def on_llm_end(self, response, *, run_id, **kwargs):
            from tradingagents.e3_tracing import _tokens

            tokens_in, tokens_out = _tokens(response)
            send("call_end", str(run_id), time.time(), tokens_in, tokens_out, None)

        def on_llm_error(self, error, *, run_id, **kwargs):
            from tradingagents.e3_tracing import _tokens

            # A failed call can still carry the provider's usage (e.g. a stream that broke mid-way).
            response = kwargs.get("response")
            tokens_in, tokens_out = _tokens(response) if response is not None else (None, None)
            send("call_end", str(run_id), time.time(), tokens_in, tokens_out,
                 service.sanitize_error(f"{type(error).__name__}: {error}", 300))

        def on_tool_start(self, serialized, input_str, **kwargs):
            child.count_tool(started=1)

        def on_tool_end(self, output, **kwargs):
            child.count_tool(finished=1)

        def on_tool_error(self, error, **kwargs):
            child.count_tool(finished=1, failed=1)

    return CallRecorder()


class _ChildRun:
    """The child's side of one run: checkpoints, heartbeats, the cancel listener and the analysis itself."""

    def __init__(self, conn, send, request):
        from tradingagents import e2_cache

        self.conn, self.send, self.request = conn, send, request
        self.cancel = threading.Event()
        self.finished = threading.Event()
        # Checkpoints: this run's E2 counters and tool calls, sent after every tool call and with every
        # heartbeat, so a parent whose worker dies or hangs still knows the latest confirmed counts.
        self.config = request.config or {}
        self.e2_on = bool(self.config.get("e2_cache_enabled", False) or e2_cache.is_enabled())
        self.e2_baseline = e2_cache.stats_snapshot()
        self.rows_baseline = e2_cache.row_count(self.config.get("data_cache_dir")) if self.e2_on else None
        self.tools = {"started": 0, "finished": 0, "failed": 0, "seq": 0}
        self.tools_lock = threading.Lock()
        # Checkpoints come from two threads (after a tool call, and with each heartbeat). One lock over
        # the whole snapshot-and-send keeps them in order: without it, a heartbeat snapshot taken before
        # a tool's E2 miss could be sent after the tool's newer checkpoint and replace it in the parent.
        self.checkpoint_lock = threading.Lock()

    def count_tool(self, *, started: int = 0, finished: int = 0, failed: int = 0) -> None:
        with self.tools_lock:
            self.tools["started"] += started
            self.tools["finished"] += finished
            self.tools["failed"] += failed
        if finished:
            self.checkpoint()

    def _e2_counts(self) -> dict | None:
        from tradingagents import e2_cache

        if not self.e2_on:
            return None
        now = e2_cache.stats_snapshot()
        counts = {key: now[key] - self.e2_baseline.get(key, 0) for key in ("hits", "misses", "skipped")}
        rows = e2_cache.row_count(self.config.get("data_cache_dir"))
        counts["saved_entries"] = (rows - self.rows_baseline
                                   if rows is not None and self.rows_baseline is not None else None)
        return counts

    def checkpoint(self) -> None:
        with self.checkpoint_lock:
            with self.tools_lock:
                tools = self.tools
                tools["seq"] += 1
                snapshot = {"seq": tools["seq"], "at": time.time(), "tool_calls_started": tools["started"],
                            "tool_calls_finished": tools["finished"], "tool_calls_failed": tools["failed"]}
            snapshot["e2_cache"] = self._e2_counts()
            self.send("checkpoint", snapshot)

    def heartbeat(self) -> None:
        while not self.finished.wait(HEARTBEAT_INTERVAL):
            self.send("heartbeat")
            with contextlib.suppress(Exception):
                self.checkpoint()

    def flush_now(self, timeout: float) -> None:
        """On cancel: export the traces of the calls completed so far, before any termination."""
        if (os.environ.get("E3_TRACE_ENABLED") or "").lower() not in {"1", "true", "yes"}:
            return
        try:
            from langfuse import get_client

            status = bounded_flush(get_client(), timeout)
        except Exception as exc:  # noqa: BLE001
            status = f"failed: {type(exc).__name__}"
        self.send("flushed", status)

    def listen(self) -> None:
        while True:
            try:
                incoming = self.conn.recv()
            except (EOFError, OSError):
                return
            if incoming and incoming[0] == "cancel":
                self.cancel.set()
                grace = incoming[1] if len(incoming) > 1 else DEFAULT_GRACE_SECONDS
                threading.Thread(target=self.flush_now, args=(max(0.5, grace * 0.5),), daemon=True).start()

    def on_event(self, event) -> None:
        if event.kind in ("budget", "deadline"):    # a limit tripped: the parent starts its grace timer
            self.send(event.kind, dict(event.state or {}))
            return
        self.send("event", event.kind, event.progress, event.resuming, _portable_messages(event.messages))

    def run(self) -> None:
        threading.Thread(target=self.listen, daemon=True).start()
        threading.Thread(target=self.heartbeat, daemon=True).start()
        try:
            result = service.run_analysis(self.request, on_event=self.on_event, cancel=self.cancel,
                                          extra_callbacks=[_call_recorder(self)])
            state = {k: v for k, v in result.final_state.items() if k != "messages"}
            self.send("result", replace(result, final_state=state, graph=None, e3=None))
        except service.AnalysisCancelled as exc:
            self.send("cancelled", _cancelled_payload(exc))
        except BaseException as exc:  # noqa: BLE001 - reported to the parent, which re-raises it
            # With what the run recorded before failing (service._record_failure), for the parent's caller.
            self.send("error", type(exc).__name__, service.sanitize_error(str(exc), 2000),
                      getattr(exc, "analysis_failure", None))
        finally:
            self.finished.set()
            with contextlib.suppress(OSError):
                self.conn.close()


def _cancelled_payload(exc) -> dict:
    return {"stage": exc.stage, "in_flight": exc.in_flight_model_calls,
            "prevented": exc.prevented_calls, "released_after": exc.released_after_seconds,
            "message": str(exc), "budget": getattr(exc, "budget", None),
            "deadline": getattr(exc, "deadline", None),
            "record": getattr(exc, "analysis_failure", None)}


def _child(conn, setup: str | None) -> None:
    """Child process: import everything, report ready, take one request, run it, report back."""
    send = _Sender(conn)
    began = time.perf_counter()
    if not _child_startup(setup, send):
        return
    send("ready", os.getpid(), round(time.perf_counter() - began, 3))
    request = _receive_request(conn)
    if request is None:
        return
    _ChildRun(conn, send, request).run()


# ------------------------------------------------------------------ the parent
class _Worker:
    def __init__(self, setup: str | None):
        self.conn, child_conn = _CTX.Pipe()
        self.started = time.monotonic()
        self.process = _CTX.Process(target=_child, args=(child_conn, setup), daemon=True,
                                    name="tradingagents-analysis")
        try:
            self.process.start()
        except BaseException:
            # A failed multiprocessing spawn must not leak either pipe end.
            child_conn.close()
            self.conn.close()
            raise
        child_conn.close()
        self.setup = setup
        self.ready = False
        self.startup_seconds: float | None = None
        self.problem = ""

    def wait_ready(self, timeout: float, cancel: threading.Event | None = None) -> bool:
        """Wait for the child's "ready"; False (with ``problem`` set) if it fails or times out.

        A set ``cancel`` ends the wait at once (``problem`` says so): the caller gave up on this
        request, so it must not keep the run slot for the rest of a slow start-up."""
        if self.ready:
            return True
        deadline = self.started + timeout
        while time.monotonic() < deadline:
            if cancel is not None and cancel.is_set():
                self.problem = STARTUP_CANCELLED
                return False
            status = self._poll_ready()
            if status is not None:
                return status
        self.problem = f"not ready after {timeout:g}s"
        return False

    def _poll_ready(self) -> bool | None:
        """One 50 ms look for the start-up message: True ready, False failed, None still starting."""
        try:
            if self.conn.poll(0.05):
                status = self._startup_message(self.conn.recv())
                if status is not None:
                    return status
        except (EOFError, OSError):
            self.problem = f"exited during start-up (exit code {self.process.exitcode})"
            return False
        if not self.process.is_alive() and not self.conn.poll(0):
            self.problem = f"exited during start-up (exit code {self.process.exitcode})"
            return False
        return None

    def _startup_message(self, message) -> bool | None:
        if message[0] == "ready":
            self.ready, self.startup_seconds = True, message[2]
            return True
        if message[0] == "startup_error":
            self.problem = message[1]
            return False
        return None

    def stop(self) -> None:
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(5)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(5)
        with contextlib.suppress(OSError):
            self.conn.close()


class WorkerPool:
    """Keeps one warm worker ready; each worker serves exactly one analysis."""

    def __init__(self, setup: str | None = None):
        self.setup = setup
        self._lock = threading.Lock()
        self._ready: _Worker | None = None
        self.replacements = 0
        self._closed = False

    def take(self, ready_timeout: float | None = None, attempts: int = 2,
             cancel: threading.Event | None = None) -> _Worker:
        """A worker that has reported ready; replaces unready ones, then gives up.

        Raises WorkerStartupCancelled as soon as ``cancel`` is set while waiting; a worker still
        starting then becomes the pool's spare, so its start-up is not wasted."""
        timeout = _env_seconds(READY_ENV, DEFAULT_READY_SECONDS) if ready_timeout is None else ready_timeout
        with self._lock:
            worker, self._ready = self._ready, None
        problems = []
        for _ in range(attempts):
            if worker is None or not worker.process.is_alive():
                if worker is not None:
                    logger.warning("analysis worker %s died while waiting as a spare (exit code %s); replacing it",
                                   worker.process.pid, worker.process.exitcode)
                    self.replacements += 1
                worker = _Worker(self.setup)
            # A spare had its own start-up time already; it gets the full timeout from now too.
            budget = timeout + max(0.0, time.monotonic() - worker.started)
            if worker.wait_ready(budget, cancel):
                return worker
            if worker.problem == STARTUP_CANCELLED:
                self._keep_as_spare(worker)
                raise WorkerStartupCancelled("the request was cancelled while its worker was starting")
            logger.warning("analysis worker %s failed to start: %s; replacing it", worker.process.pid, worker.problem)
            problems.append(worker.problem)
            self.replacements += 1
            worker.stop()
            worker = None
        raise WorkerStartupError("no analysis worker became ready: " + "; ".join(problems))

    def _keep_as_spare(self, worker: _Worker) -> None:
        """A healthy worker whose request was cancelled before it ran: keep it warm, or stop it."""
        worker.problem = ""
        with self._lock:
            if self._ready is None and not self._closed and not _SHUTTING_DOWN.is_set() \
                    and worker.process.is_alive():
                self._ready = worker
                return
        worker.stop()

    def replenish(self) -> None:
        def start():
            if _SHUTTING_DOWN.is_set() or self._closed:
                return
            try:
                fresh = _Worker(self.setup)
            except OSError as exc:
                # An optional warm spare may fail to spawn during shutdown or
                # transient OS pipe failures. The next take() can start one.
                logger.warning("analysis worker prestart failed: %s", exc)
                return
            with self._lock:
                # A pool closed while this spare was starting must not keep it.
                if self._ready is None and not _SHUTTING_DOWN.is_set() and not self._closed:
                    self._ready = fresh
                    return
            fresh.stop()
        if not _SHUTTING_DOWN.is_set() and not self._closed:
            threading.Thread(target=start, daemon=True, name="tradingagents-worker-prestart").start()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            worker, self._ready = self._ready, None
        if worker is not None:
            worker.stop()


_POOLS: dict[str | None, WorkerPool] = {}


@atexit.register
def _shutdown() -> None:
    """No new workers once the interpreter is exiting; stop the warm ones."""
    _SHUTTING_DOWN.set()
    for pool in list(_POOLS.values()):
        pool.close()


def pool_for(setup: str | None = None) -> WorkerPool:
    if setup not in _POOLS:
        _POOLS[setup] = WorkerPool(setup)
    return _POOLS[setup]


def _reap(worker: _Worker) -> None:
    """Let a finished child exit on its own; stop it if teardown takes unreasonably long."""
    worker.process.join(30)
    if worker.process.is_alive():
        worker.stop()
    with contextlib.suppress(OSError):
        worker.conn.close()


@dataclass
class _Tally:
    calls: dict = field(default_factory=dict)       # run_id -> record, in start order

    # step key -> when the parent heard of the step's first call, on the parent's monotonic clock. The
    # child's "start" times are wall clock (kept for the records); a clock step must not move a deadline.
    step_started: dict = field(default_factory=dict)

    def start(self, run_id, agent, model, at, step=None, *, received: float | None = None):
        received = time.monotonic() if received is None else received
        key = step if step is not None else run_id
        self.calls[run_id] = {"agent": agent, "model": model, "start": at, "end": None,
                              "input_tokens": None, "output_tokens": None, "error": None, "step": step,
                              "received_mono": received, "step_key": key}
        self.step_started.setdefault(key, received)

    def overdue_step(self, now: float, limit: float) -> tuple[str, float] | None:
        """(agent, seconds) of a model call whose step has run longer than ``limit`` (``now``: monotonic)."""
        for record in self.in_flight:
            first = self.step_started.get(record["step_key"], record["received_mono"])
            if now - first >= limit:
                return record["agent"], now - first
        return None

    def end(self, run_id, at, tokens_in, tokens_out, error):
        record = self.calls.get(run_id)
        if record is not None:
            record.update(end=at, input_tokens=tokens_in, output_tokens=tokens_out, error=error)

    @property
    def in_flight(self) -> list[dict]:
        return [r for r in self.calls.values() if r["end"] is None]


def _newer_checkpoint(current: dict | None, incoming: dict, received: float) -> dict | None:
    """Keep the newest checkpoint by its sequence number, whatever order the messages arrived in."""
    if current is not None and incoming.get("seq", 0) < current.get("seq", 0):
        return current
    return {**incoming, "received_mono": received}


def _checkpoint_view(checkpoint: dict | None) -> dict | None:
    """The child's last checkpoint, labelled as what it is: confirmed up to then, a lower bound after."""
    if not checkpoint:
        return None
    return {
        "tool_calls_started": checkpoint.get("tool_calls_started"),
        "tool_calls_finished": checkpoint.get("tool_calls_finished"),
        "tool_calls_failed": checkpoint.get("tool_calls_failed"),
        "e2_cache": checkpoint.get("e2_cache"),
        "taken_seconds_before_failure": round(max(0.0, time.monotonic() - checkpoint.get("received_mono",
                                                                                         time.monotonic())), 1),
        "basis": ("last checkpoint the worker sent before it failed: counts are confirmed up to then and are "
                  "a lower bound for the whole run"),
    }


def _read_json_file(path) -> dict | None:
    if path is None:
        return None
    with contextlib.suppress(OSError, ValueError):
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return None


def _reported_tokens(finished: list[dict], key: str) -> int:
    return sum(r[key] or 0 for r in finished)


def _streamed_call_counts(tally: _Tally) -> dict:
    """LLM call and token counts from the calls the child streamed (confirmed per call)."""
    calls = list(tally.calls.values())
    finished = [r for r in calls if r["end"] is not None]
    failed = sum(1 for r in finished if r["error"])
    tokens_in = _reported_tokens(finished, "input_tokens")
    tokens_out = _reported_tokens(finished, "output_tokens")
    return {"llm_calls": len(calls), "tokens_in": tokens_in, "tokens_out": tokens_out,
            "tokens_total": tokens_in + tokens_out, "llm_calls_failed": failed,
            "llm_calls_succeeded": len(finished) - failed, "llm_calls_in_flight": len(calls) - len(finished)}


def _checkpoint_usage(view: dict | None) -> dict:
    """Tool calls and E2 counts from the worker's last checkpoint (a lower bound; None where none was sent)."""
    return {"tool_calls": view["tool_calls_started"] if view else None,
            "e2_cache": ({**view["e2_cache"], "complete": False} if view and view["e2_cache"] else None),
            "worker_checkpoint": view}


def _partial_usage(request, tally: _Tally, began: float, reason: str, e3_path: Path | None,
                   checkpoint: dict | None, status: str, category: str) -> dict:
    counts = _streamed_call_counts(tally)
    cost = service.e3_cost(_read_json_file(e3_path))
    return {
        "llm_calls": counts["llm_calls"], **_checkpoint_usage(_checkpoint_view(checkpoint)),
        **{key: counts[key] for key in ("tokens_in", "tokens_out", "tokens_total")},
        "elapsed_seconds": round(time.monotonic() - began, 1),
        "run_id": request.run_id, "source": request.source, "status": status,
        "error": service.sanitize_error(reason),
        **{key: counts[key] for key in ("llm_calls_failed", "llm_calls_succeeded", "llm_calls_in_flight")},
        "tokens_note": ("from the calls the worker reported before it failed (confirmed per call); calls "
                        "in flight reported none"),
        "metrics_basis": ("LLM calls and tokens: confirmed per call by the worker's messages. Tool calls and "
                          "E2 counts: the worker's last checkpoint (see worker_checkpoint), a lower bound; "
                          "null where the worker sent none."),
        "error_category": category,
        "e3_cost": {"estimated_cost_usd": cost["estimated_cost_usd"], "basis": cost["basis"],
                    "partial_cost_usd": cost["partial_cost_usd"], "note": cost["note"]},
    }


def _write_partial_usage(request, tally: _Tally, began: float, reason: str, e3_path: Path | None,
                         budget_info: dict | None, checkpoint: dict | None = None, *, status: str = "failed",
                         category: str = "worker_failure",
                         deadline_info: dict | None = None) -> tuple[dict | None, Path | None]:
    """token_usage.json for a run whose worker failed, from the calls the child streamed.

    Only what the parent saw: completed calls with the tokens they reported; calls still running
    have none. E2 counters lived in the child and are unknown. Never raises.
    """
    try:
        usage = _partial_usage(request, tally, began, reason, e3_path, checkpoint, status, category)
        for key, value in (("run_budget", budget_info), ("run_deadline", deadline_info),
                           ("e3_summary_path", str(e3_path) if e3_path is not None else None)):
            if value:
                usage[key] = value
        config = request.config if request.config is not None else service.config_for_source(request.source)
        target = service.run_directory(config, request.ticker, request.trade_date)
        target.mkdir(parents=True, exist_ok=True)
        path = target / "token_usage.json"
        path.write_text(json.dumps(usage, indent=2), encoding="utf-8")
        # The child was stopped before it could record the run: the parent writes its run record.
        service._store_run(config, request, request.run_id, status, usage, e3_summary_path=e3_path,
                           error=usage["error"], error_category=category)
        return usage, path
    except Exception:  # noqa: BLE001
        logger.warning("could not record the failed run %s", request.run_id, exc_info=True)
        return None, None


def _terminated_call_records(records: list, now: float) -> list[dict]:
    first = min((r["start"] for _, r in records), default=now)
    return [{
        "run_id": run_id, "agent": r["agent"], "model": r["model"],
        "start_offset_ms": round((r["start"] - first) * 1000, 2),
        "latency_ms": round(((r["end"] or now) - r["start"]) * 1000, 2),
        "input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"],
        "error": r["error"] or ("in flight when the worker was terminated" if r["end"] is None else None),
    } for run_id, r in records]


def _e3_pricing() -> dict | None:
    if not os.environ.get("E3_PRICING_JSON"):
        return None
    try:
        return json.loads(Path(os.environ["E3_PRICING_JSON"]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _mark_terminated(summary: dict, request, tally: _Tally, flush_status: str | None,
                     checkpoint: dict | None) -> None:
    in_flight = tally.in_flight
    summary.update(
        run_id=request.run_id, source=request.source, terminated=True,
        trace_complete=False, incomplete_calls=len(in_flight),
        in_flight_at_termination=[{"agent": r["agent"], "model": r["model"]} for r in in_flight],
        langfuse_flush=flush_status or "not attempted",
        langfuse_flushed=flush_status == "ok",
        billing_note=("calls in flight when the worker was terminated were abandoned, not undone: the provider "
                      "may still bill them; their tokens are unknown and not estimated"),
        worker_checkpoint=_checkpoint_view(checkpoint),
    )


def _write_terminated_e3(request, tally: _Tally, began: float, reason: str, status: str,
                         flush_status: str | None, checkpoint: dict | None = None) -> Path | None:
    """The E3 summary of a terminated run, from the call records the child streamed.

    Completed calls keep their reported tokens. Calls in flight have no end, no
    tokens and are marked ``complete: false``; nothing is estimated for them.
    """
    if (os.environ.get("E3_TRACE_ENABLED") or "").lower() not in {"1", "true", "yes"}:
        return None
    from tradingagents.e3_tracing import E3MetricsCallback

    callback = E3MetricsCallback()
    records = list(tally.calls.items())
    callback.records = _terminated_call_records(records, time.time())
    summary = callback.summary(ticker=request.ticker, analysis_date=request.trade_date, status=status,
                               wall_time_seconds=time.monotonic() - began, run_error=reason, pricing=_e3_pricing())
    for entry, (_, r) in zip(summary["per_call"], records, strict=True):
        entry["complete"] = r["end"] is not None
    _mark_terminated(summary, request, tally, flush_status, checkpoint)
    target = Path(os.getenv("E3_RESULTS_DIR", "e3_results"))
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{request.ticker}_{request.trade_date}_{request.run_id}_e3.json"
    path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return path


def _worker_raise_cancelled(request, outcome):
    info = outcome[1]
    if info.get("deadline"):
        exc = service.AnalysisDeadlineExceeded(request.run_id, info["stage"], info["in_flight"],
                                               info["prevented"], deadline=info["deadline"])
        if info.get("record"):
            exc.analysis_failure = info["record"]
            exc.usage_path = service.run_directory(request.config, request.ticker, request.trade_date) \
                / "token_usage.json"
    elif info.get("budget"):
        exc = service.AnalysisBudgetExceeded(request.run_id, info["stage"], info["in_flight"],
                                             info["prevented"], budget=info["budget"])
    else:
        exc = service.AnalysisCancelled(request.run_id, info["stage"], info["in_flight"], info["prevented"])
    exc.released_after_seconds = info["released_after"]
    exc.args = (info["message"],)
    exc.terminated = False
    raise exc


_ABANDONED = ("were abandoned, not undone: the provider may still bill them)")


def _termination_reason(kind, request, in_flight: int, deadline_info, budget_info, stop_grace,
                        silence_limit) -> str:
    if kind != "terminated":
        return (f"analysis {request.run_id} failed: the worker sent no heartbeat for {silence_limit:g}s "
                f"and was terminated ({in_flight} model call(s) in flight {_ABANDONED}")
    stopped = (f"was stopped by its deadline ({deadline_info.get('reason')})" if deadline_info
               else f"was stopped by its per-run limit ({budget_info.get('reason')})" if budget_info
               else "was cancelled")
    return (f"analysis {request.run_id} {stopped}; the worker did not stop within {stop_grace:g}s "
            f"and was terminated ({in_flight} model call(s) in flight {_ABANDONED}")


def _termination_status(kind, deadline_info, budget_info) -> str:
    if kind != "terminated":
        return "failed"
    return "deadline_exceeded" if deadline_info else "budget_exceeded" if budget_info else "cancelled"


def _stopped_exception(request, tally, began, reason, e3_path, in_flight: int, deadline_info, budget_info,
                       checkpoint):
    """The exception for a cancelled, deadline- or limit-stopped run whose worker had to be terminated."""
    if deadline_info:
        exc = service.AnalysisDeadlineExceeded(request.run_id, "by terminating the worker", in_flight, 0,
                                               deadline=deadline_info)
        exc.analysis_failure, exc.usage_path = _write_partial_usage(
            request, tally, began, reason, e3_path, budget_info, checkpoint, status="deadline_exceeded",
            category="timeout", deadline_info=deadline_info)
        return exc
    if budget_info:
        return service.AnalysisBudgetExceeded(request.run_id, "by terminating the worker", in_flight, 0,
                                              budget=budget_info)
    return service.AnalysisCancelled(request.run_id, "by terminating the worker", in_flight, 0)


def _worker_raise_terminated(kind, outcome, request, tally, began, cancel_sent_at, stop_grace,
                             deadline_info, budget_info, silence_limit, flush_status, checkpoint):
    in_flight = len(tally.in_flight)
    reason = _termination_reason(kind, request, in_flight, deadline_info, budget_info, stop_grace, silence_limit)
    status = _termination_status(kind, deadline_info, budget_info)
    e3_path = _write_terminated_e3(request, tally, began, reason, status, flush_status, checkpoint)
    if kind == "unresponsive":
        error = WorkerUnresponsive(reason)
        error.e3_summary_path = e3_path
        error.analysis_failure, error.usage_path = _write_partial_usage(
            request, tally, began, reason, e3_path, budget_info, checkpoint)
        raise error
    waited = round(time.monotonic() - cancel_sent_at, 3)
    exc = _stopped_exception(request, tally, began, reason, e3_path, in_flight, deadline_info, budget_info,
                             checkpoint)
    exc.released_after_seconds = waited
    exc.args = (reason,)
    exc.terminated = True
    exc.e3_summary_path = e3_path
    exc.worker_checkpoint = _checkpoint_view(checkpoint)
    exc.langfuse_flush = flush_status or "not attempted"
    raise exc


def _worker_raise_error(outcome, request):
        _, name, text, *rest = outcome
        if name == "AnalysisBusyError":
            raise service.AnalysisBusyError(text)
        if name == "FallbackConfigError":     # keep its "configuration" category across the process boundary
            from tradingagents.e1_routing import FallbackConfigError

            error = FallbackConfigError(text)
        else:
            error = ValueError(text) if name in ("ValueError",) else RuntimeError(f"{name}: {text}")
        partial = rest[0] if rest else None
        if partial:                          # written by the child (service._record_failure)
            error.analysis_failure = partial
            error.e3_summary_path = Path(partial["e3_summary_path"]) if partial.get("e3_summary_path") else None
            error.usage_path = service.run_directory(request.config, request.ticker, request.trade_date) \
                / "token_usage.json"
        raise error


def _worker_finish_outcome(outcome, request, tally, began, cancel_sent_at, stop_grace, deadline_info, budget_info, silence_limit, flush_status, checkpoint):
    kind = outcome[0]
    if kind == "result":
        return outcome[1]
    if kind == "cancelled":
        _worker_raise_cancelled(request, outcome)
    if kind in ("terminated", "unresponsive"):
        _worker_raise_terminated(kind, outcome, request, tally, began, cancel_sent_at, stop_grace,
                                 deadline_info, budget_info, silence_limit, flush_status, checkpoint)
    if kind == "error":
        _worker_raise_error(outcome, request)
    reason = f"analysis {request.run_id} failed: the analysis worker exited unexpectedly (exit code {outcome[1]})"
    e3_path = _write_terminated_e3(request, tally, began, reason, "failed", flush_status, checkpoint)
    error = RuntimeError(reason)
    error.e3_summary_path = e3_path
    error.analysis_failure, error.usage_path = _write_partial_usage(request, tally, began, reason, e3_path,
                                                                    budget_info, checkpoint)
    raise error


def _worker_receive(worker):
    """Read one worker message, or report a child exit without mislabeling it a timeout."""
    try:
        ready = worker.conn.poll(0.05)
    except (EOFError, OSError):
        ready = False
    if not ready:
        if not worker.process.is_alive():
            try:
                if worker.conn.poll(0):
                    return "retry", None
            except (EOFError, OSError):
                pass
            return "died", ("died", worker.process.exitcode)
        return "retry", None
    try:
        return "message", worker.conn.recv()
    except (EOFError, OSError):
        # All messages were consumed: a dead child exited without reporting an outcome.
        worker.process.join(2)
        if not worker.process.is_alive():
            return "died", ("died", worker.process.exitcode)
        return "retry", None


def _deadline_reached(deadline, which: str, reason: str) -> dict:
    """The run_deadline record for a deadline this parent enforced."""
    return {"analysis_seconds": deadline.analysis_seconds, "step_seconds": deadline.step_seconds,
            "target_seconds": deadline.target_seconds, "elapsed_seconds": round(deadline.elapsed(), 1),
            "exhausted": True, "which": which, "reason": reason, "enforced_by": "parent"}


_FINAL_MESSAGES = ("result", "cancelled", "error")


class _Supervisor:
    """The parent's side of one worker run: start-up, cancel, deadlines, heartbeats and the child's messages."""

    def __init__(self, request, *, grace: float, silence_limit: float, on_event, cancel):
        self.request, self.grace, self.silence_limit = request, grace, silence_limit
        self.on_event, self.cancel = on_event, cancel
        self.tally, self.began = _Tally(), time.monotonic()      # began: for durations only
        self.cancel_sent_at = None
        self.flush_status = None
        self.budget_info = None         # set when the child reports that the run's limit tripped
        self.deadline_info = None       # set when a deadline is reached (the child's guard or this parent)
        self.checkpoint = None          # the child's latest E2 / tool-call counts, with when they were taken
        self.deadline = request.deadline
        self.stop_grace = grace         # shortened to the deadline's grace when a deadline stops the run
        self.outcome = None
        self.worker = None
        self.last_heard = None

    # ------------------------------------------------------------ start-up
    def _not_started(self, reason: str):
        return service.AnalysisDeadlineExceeded(self.request.run_id, "before it started", 0, 0,
                                                deadline=_deadline_reached(self.deadline, "analysis", reason))

    @staticmethod
    def _ready_wait(remaining: float | None, ready_timeout: float | None) -> float | None:
        """How long to wait for a ready worker: worker start-up counts against the deadline."""
        if remaining is None:
            return ready_timeout
        return min(remaining, ready_timeout if ready_timeout is not None
                   else _env_seconds(READY_ENV, DEFAULT_READY_SECONDS))

    def _deadline_gone(self) -> bool:
        deadline = self.deadline
        return deadline is not None and deadline.remaining() is not None and deadline.remaining() <= 0

    def start(self, pool, ready_timeout: float | None) -> None:
        deadline = self.deadline
        remaining = deadline.remaining() if deadline is not None else None
        if remaining is not None and remaining <= 0:
            raise self._not_started(f"analysis deadline reached before a worker was ready "
                                    f"({deadline.analysis_seconds:g} s)")
        self.worker = self._take_worker(pool, remaining, ready_timeout)
        sent = self.request if deadline is None else replace(self.request, deadline=deadline.for_handoff())
        self.worker.conn.send(("run", sent, dict(os.environ)))
        self.last_heard = time.monotonic()

    def _take_worker(self, pool, remaining: float | None, ready_timeout: float | None):
        """A ready worker from the pool. A cancel (MCP timeout, client gone, cancel button) while one
        is starting ends the wait at once, so the run slot is released without waiting out start-up."""
        if self.cancel is not None and self.cancel.is_set():
            raise service.AnalysisCancelled(self.request.run_id, "before the worker started")
        try:
            return pool.take(self._ready_wait(remaining, ready_timeout),
                             attempts=2 if remaining is None or remaining > 5 else 1, cancel=self.cancel)
        except WorkerStartupCancelled:
            raise service.AnalysisCancelled(self.request.run_id, "while the worker was starting") from None
        except WorkerStartupError:
            if self._deadline_gone():
                raise self._not_started("analysis deadline reached while the worker was starting") from None
            raise

    # ------------------------------------------------------------ stopping
    def _send_cancel(self, grace: float) -> None:
        """Ask the child to stop (once); the grace timer starts now."""
        if self.cancel_sent_at is not None:
            return
        self.cancel_sent_at = time.monotonic()
        with contextlib.suppress(BrokenPipeError, OSError):
            self.worker.conn.send(("cancel", grace))

    def _deadline_due(self) -> dict | None:
        """The parent-enforced deadline record when the analysis or a model step is past its deadline."""
        deadline = self.deadline
        if deadline.passed():
            return _deadline_reached(deadline, "analysis", f"analysis deadline reached: {deadline.elapsed():.1f} s "
                                                           f"of {deadline.analysis_seconds:g} s")
        if deadline.step_seconds is None:
            return None
        # A call in flight past its step's deadline cannot be refused by the child's guard
        # (it is already running), so the parent acts; the slack lets the guard go first.
        overdue = self.tally.overdue_step(time.monotonic(), deadline.step_seconds + STEP_DEADLINE_SLACK)
        if not overdue:
            return None
        return _deadline_reached(deadline, "step", f"model step deadline reached: {overdue[0]} has "
                                                   f"waited {overdue[1]:.1f} s of {deadline.step_seconds:g} s")

    def _check_deadline(self) -> None:
        # The first reason to stop wins: a cancel or budget stop already under way is not relabelled.
        if (self.deadline is None or self.deadline_info is not None or self.budget_info is not None
                or self.cancel_sent_at is not None):
            return
        self.deadline_info = self._deadline_due()
        if self.deadline_info is not None:
            self.stop_grace = min(self.grace, self.deadline.grace_seconds)
            self._send_cancel(self.stop_grace)

    def _timed_out(self) -> bool:
        """Terminate a child past its stop grace or silent past the heartbeat limit; True when it was."""
        if self.cancel_sent_at is not None and time.monotonic() - self.cancel_sent_at > self.stop_grace:
            self.worker.stop()
            self.outcome = ("terminated",)
            return True
        if time.monotonic() - self.last_heard > self.silence_limit:
            logger.warning("analysis worker %s sent nothing for %.0fs; terminating it",
                           self.worker.process.pid, self.silence_limit)
            self.worker.stop()
            self.outcome = ("unresponsive",)
            return True
        return False

    # ------------------------------------------------------------ the child's messages
    def _on_limit(self, message) -> None:
        # The child is stopping itself; if a model call hangs, terminate it after the grace
        # period exactly as for a cancel by the person.
        kind = message[0]
        if kind == "budget" and self.deadline_info is None:
            self.budget_info = message[1]
        elif kind == "deadline" and self.budget_info is None:
            self.deadline_info = {**message[1], "enforced_by": "worker"}
            self.stop_grace = min(self.grace, self.deadline.grace_seconds) if self.deadline is not None else self.grace
        self._send_cancel(self.stop_grace)

    def _on_event(self, message) -> None:
        if self.on_event is None:
            return
        _, event_kind, progress, resuming, messages = message
        self.on_event(service.AnalysisEvent(self.request.run_id, event_kind, messages, None, resuming, progress))

    def _on_checkpoint(self, message) -> None:
        self.checkpoint = _newer_checkpoint(self.checkpoint, message[1], self.last_heard)

    def _on_flushed(self, message) -> None:
        self.flush_status = message[1]

    def _on_final(self, message) -> None:
        self.outcome = message

    _HANDLERS = {
        "call_start": lambda self, m: self.tally.start(*m[1:], received=self.last_heard),
        "call_end": lambda self, m: self.tally.end(*m[1:]),
        "flushed": _on_flushed,
        "checkpoint": _on_checkpoint,
        "budget": _on_limit,
        "deadline": _on_limit,
        "event": _on_event,
        **dict.fromkeys(_FINAL_MESSAGES, _on_final),
    }

    def loop(self) -> None:
        while self.outcome is None:
            if self.cancel is not None and self.cancel.is_set():
                self._send_cancel(self.grace)
            self._check_deadline()
            if self._timed_out():
                break
            read_status, message = _worker_receive(self.worker)
            if read_status == "retry":
                continue
            if read_status == "died":
                self.outcome = message
                continue
            self.last_heard = time.monotonic()
            handler = self._HANDLERS.get(message[0])
            if handler is not None:
                handler(self, message)

    # ------------------------------------------------------------ after the run
    def cleanup(self, pool, record_calls: list | None) -> None:
        worker, outcome = self.worker, self.outcome
        if worker is not None and outcome is not None and outcome[0] in _FINAL_MESSAGES:
            # The child has finished its work and reported (E3 saved before the result is sent);
            # what remains is interpreter teardown (~1 s), so it exits in the background.
            threading.Thread(target=_reap, args=(worker,), daemon=True, name="tradingagents-worker-reap").start()
        elif worker is not None and (outcome is None or outcome[0] not in ("terminated", "unresponsive")):
            worker.process.join(5)
            if worker.process.is_alive():
                worker.stop()
        service._RUN_LOCK.release()
        pool.replenish()
        if record_calls is not None:        # tests: the parent's view of every model call
            record_calls.extend(dict(r) for r in self.tally.calls.values())

    def finish(self) -> service.AnalysisResult:
        return _worker_finish_outcome(self.outcome, self.request, self.tally, self.began, self.cancel_sent_at,
                                      self.stop_grace, self.deadline_info, self.budget_info, self.silence_limit,
                                      self.flush_status, self.checkpoint)


def run_in_worker(request: service.AnalysisRequest, *, on_event=None, cancel: threading.Event | None = None,
                  grace: float | None = None, setup: str | None = None, ready_timeout: float | None = None,
                  heartbeat_timeout: float | None = None, record_calls: list | None = None,
                  **_ignored) -> service.AnalysisResult:
    """Run one analysis in a child process; same contract as ``service.run_analysis``.

    Raises AnalysisBusyError when a run holds this process's slot, AnalysisCancelled
    (``terminated`` set when the child had to be stopped), WorkerStartupError when no
    worker became ready, WorkerUnresponsive when one stopped sending heartbeats, and
    other failures as RuntimeError with the child's error type and message.
    """
    if worker_mode() == "inline" and setup is None:
        return service.run_analysis(request, on_event=on_event, cancel=cancel)
    if not service._RUN_LOCK.acquire(blocking=False):
        raise service.AnalysisBusyError("another analysis is running in this process; try again when it finishes")
    grace = grace_seconds() if grace is None else grace
    silence_limit = _env_seconds(HEARTBEAT_ENV, DEFAULT_HEARTBEAT_SECONDS) if heartbeat_timeout is None \
        else heartbeat_timeout
    # Resolve the configuration here, in the server: the child must run with the settings the
    # request was made under, not with whatever its own defaults resolve to.
    request = replace(request, run_id=request.run_id or service.new_run_id(),
                      config=request.config if request.config is not None
                      else service.config_for_source(request.source))
    pool = pool_for(setup)
    supervisor = _Supervisor(request, grace=grace, silence_limit=silence_limit, on_event=on_event, cancel=cancel)
    try:
        supervisor.start(pool, ready_timeout)
        supervisor.loop()
    finally:
        supervisor.cleanup(pool, record_calls)
    return supervisor.finish()


def prewarm(setup: str | None = None) -> None:
    """Start a spare worker in the background now, so the first analysis does not pay the ~2-3 s start-up.

    No-op in inline mode (unless a test ``setup`` is given, as run_in_worker does). The spare adopts each
    request's environment when it is used, as any spare does.
    """
    if worker_mode() == "process" or setup is not None:
        pool_for(setup).replenish()


def analysis_runner():
    """The runner the dashboard and MCP server use: a worker process, unless configured inline."""
    return run_in_worker if worker_mode() == "process" else service.run_analysis
