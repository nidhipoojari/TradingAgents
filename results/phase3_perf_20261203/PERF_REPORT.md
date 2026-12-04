# Phase 3 CLI performance: diagnosis, fixes, measured results — 2026-12-03

Offline only: no Gemini call, no Alpaca order. Labels: **live** (your benchmark
`eval/phase3_live_20261203_180150`, not rerun), **offline measured** (this machine, scripted models).

## 1. Where the live time went (from the saved live traces)

Each run's directory is created just before its subprocess starts; wall time gives the end; the E3 summary
gives the session start and save. Seconds:

| Run | Wall | Start → E3 session | E3 session | of which Gemini busy | E3 save → exit |
|---|---|---|---|---|---|
| 01 NVDA | 63.4 | 17.1 (cold disk cache) | 44.1 | 39.4 (incl. a 503 → E1 backup) | 2.2 |
| 02 NVDA | 58.5 | 7.0 | 48.7 | 45.9 | 2.8 |
| 03 NVDA | 45.6 | 10.0 | 32.9 | 30.3 | 2.7 |
| 04 AAPL | 50.9 | 9.1 | 36.2 | 32.0 | 5.6 |
| 05 MSFT | 45.0 | 12.0 | 31.3 | 27.3 | 1.7 |

- **Gemini's own response time is the larger part: 27.3–45.9 s per run (median 32.0 s).** In 4 of 5 runs Gemini
  alone took longer than Phase 2's whole 29.6 s median. The replay profile from the earlier live run had 24.1 s
  of model time for the same 10 calls. Run 01 also got `503 UNAVAILABLE … high demand` from Google.
- **Our own overhead: 9.8–19.3 s per run outside the analysis** (start-up before E3, shutdown after it), plus
  2–3 s inside the session before the first model call (graph build, Gemini client import, data).
- Inside the session, time between model calls was 0.5–1.9 s: not a bottleneck.

## 2. Offline timeline of the same CLI command (before any change)

`scripts/cli_timeline_offline.py` runs the live harness's exact command and environment with scripted models
(model time ≈ 0), so what remains is our code. Median of 4 fresh processes: **9.44 s**, of which imports 6.81 s,
CLI set-up 0.08 s, analysis non-model work 0.47 s, and **1.78 s of interpreter teardown after the last atexit
handler**. Import profile: `cli.display` → analyst graph → `fundamentals_analyst` → `yfinance` (1.4 s);
`cli.prompts` / `cli.main` → `openai_client` → `langchain_openai` / `openai` (1.5 s), loaded on every run only
to read the constant `SIGNED_IN_PROVIDERS`, even for Gemini.

## 3. Fixes (each measured)

| Fix | Files | Result |
|---|---|---|
| The CLI no longer imports `langchain_openai` / `openai` unless the provider is in the OpenAI family | new `tradingagents/llm_clients/provider_names.py`; `cli/main.py`, `cli/prompts.py`, `cli/selections.py` | `import cli.main` 5.0–5.9 s → 3.4–4.0 s; a Gemini run through E1 routing loads no OpenAI SDK; OpenAI still loads and builds its client on demand |
| Fast exit: after the CLI finishes, run everything a normal exit does (join non-daemon threads, all atexit handlers incl. E3 save, Langfuse/OTEL and logging shutdown, gc, flush every open file and stdio), then `os._exit` with the same status, skipping module teardown | `cli/main.py` (`main`, `_exit_code`, `_flush_open_files`); `pyproject.toml` entry `cli.main:main` | teardown 1.45–1.49 s → 0.34–0.35 s. Uncaught exceptions take the normal path. Exit codes and `--help` output identical to before |

| `policy_for()` (called by `service.describe_for` at the start of every run, in the parent / MCP server process) no longer imports `openai_client` just to look up a name | `tradingagents/llm_clients/retry_policy.py` | Found by the full suite: once the CLI stopped preloading `langchain_openai`, this first-use import (1.5–3 s, holding the import lock) stalled a worker's parent past its 3 s heartbeat limit and a healthy worker was killed (`test_a_frozen_worker_still_reports_its_last_checkpoint`, reproduced with `test_deadlines_and_limits.py` + that file; passes with the fix). Traced with an import hook; regression test added |

A test written for the fast exit first found that a buffered file still open at exit would lose its data under
`os._exit` (a normal exit flushes it during teardown); `_flush_open_files` fixes that and the test checks it.

### Before / after, same machine, alternating, 3 fresh processes each (offline measured)

| Median | Before (HEAD 4b02f39) | After | Change |
|---|---|---|---|
| Imports | 5.10–5.50 s | 3.50–3.78 s | −1.6 s |
| Teardown after atexit | 1.45–1.49 s | 0.34–0.35 s | −1.1 s |
| Whole CLI run, scripted models | 7.06–7.45 s | 4.29–4.64 s | **−2.8 s (−38%)** |

Raw: `timeline_before_r*.json`, `timeline_after_r*.json`.

## 4. What remains, and what is outside our control

- **Gemini (Google): 27–46 s per run in the live benchmark.** No code change here shortens Google's response
  time; the model, prompts and call count are unchanged (10 calls, as Phase 2). On a day when Gemini answers as
  it did for the replay profile (~24 s), Phase 3 would be ≈ 24 + ~4.5 s of our overhead.
- Imports still ~3.5 s: the agent graph, `pandas`, `yfinance` and LangChain are needed by every analysis.
  Lazy-loading them would only move the time into the run.
- Live-only costs not reproducible offline: the real Langfuse client (~1–2 s import) and the Gemini SDK
  (~1.5–2.7 s import) are needed when E3 is on and for Gemini; Langfuse's own exit-time shutdown (1.7–5.6 s
  live after the E3 save, vs 1.5 s offline) talks to the Langfuse server and still runs (it must, to not lose
  traces). A rerun of the live benchmark is needed to measure the new end-to-end figure.
- Estimated effect on the live median, if Gemini behaved as on 2026-12-03: 50.9 s − ~2.8 s ≈ 48 s. That is an
  estimate from offline savings, not a measurement.

## 5. Verification

`checks/run_log.txt` (offline measured, `scripts/phase3_offline_checks.sh`):

- Ruff: all checks passed. `git diff --check`: clean.
- Lizard `-C 10 -L 60` on 30 files (the 29 + new `provider_names.py`): 572 functions, avg CCN 3.7, **0 violations**.
- Section 4.1 and 4.3 tests: 62 passed.
- Full suite: **2,189 passed, 0 failed, 0 errors**, 1 skipped (`langchain_aws` not installed, as before),
  1 deselected (project setting, as before), **20 warnings** (the known unknown-model RuntimeWarnings; limit 20).
- New tests: `tests/test_provider_names.py` (3), `tests/test_cli_fast_exit.py` (6).
- CLI, provider paths: `--help` / unknown command exit codes and output identical to HEAD; a Gemini tier client is
  built through E1 routing with no OpenAI SDK loaded; an OpenAI client still builds on demand. F1, F2, E1, E2, E3
  are covered by the Section 4.1/4.3 and full-suite tests above (offline: scripted models, no network, no orders).
- **Pending live:** an end-to-end rerun of the 5-run Gemini benchmark (paid; not run here).
