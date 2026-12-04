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

- **Correction (supersedes an earlier reading of this table):** the slowdown is mostly *not* Gemini. Split of each
  run into time waiting on Gemini and everything else (`wall_seconds − e3_llm_busy_seconds`, from each `runs.csv`):

| Live runs (5 each unless noted) | Not-Gemini time | Before 1st call (local) | Between calls (local) | Gemini time | Tokens in |
|---|---|---|---|---|---|
| Phase 2, 2026-11-14 (`eval/phase2`) | 4.6–5.8 s | 0.71–0.84 s | 0.20–0.70 s | 21.5–25.6 s (NVDA) | 26.3k–27.4k |
| Phase 3 matched, 2026-11-27/28 (3 runs) | 4.3–5.5 s | 0.84–1.03 s | 0.53–0.80 s | 21.1–25.9 s | 21.2k–27.1k |
| Phase 3 benchmark, 2026-12-03 | **12.7–24.0 s** | **1.98–2.86 s** | 0.49–1.87 s | 27.3–45.9 s | 20.3k–23.2k |

- The same Phase 3 design ran at Phase 2 speed on Nov 27–28. On Dec 3 even purely local steps (before the first
  call, between calls) were 2–3× slower, while each run sent *fewer* tokens than before. That pattern points to
  the conditions of that benchmark (a busy computer is the most likely, plus a slower Gemini: one 503 "high
  demand"), not to the code. It cannot be proven from the saved files: nothing records what else was running.
  "Gemini time" is measured from our callbacks, so it too includes local processing and grows on a busy machine.
- **Tracing:** Phase 2 ran with E3 tracing on as well (`PHASE2` env in `scripts/phase2_eval.py`), so it is not a
  new Phase 3 cost. Measured: ~0.013 s per run to record traces locally, plus the final send to Langfuse
  (0.18–1.07 s on Nov 28, 0.60–1.06 s on Dec 3), capped at 10 s. Phase 2 did not time the send, so there is no
  Phase 2 number for it.
- **Running calls in parallel:** the analysts already run at the same time (`graph/setup.py`); the benchmark uses
  one analyst. The other calls are a debate chain (Bull → Bear → Research Manager → Trader → three risk analysts →
  Portfolio Manager) where each reads the previous answer, so running them in parallel would change the method.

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

## 4. What remains

- The code-side fixes above lower our overhead further (offline, the current CLI path takes 2.8–3.6 s vs
  5.9–6.8 s for the Phase 2 code, on an idle machine, scripted models).
- Gemini's own response time varies with Google's load and is outside our control.
- **Next step (paid, needs approval):** rerun the 5-run benchmark with nothing else running on the computer,
  alternating Phase 2 and Phase 3, so both face the same Gemini and the same machine. Expected from the Nov 27–28
  matched runs: Phase 3 in Phase 2's range (25–31 s). That is an expectation, not a measurement.

## 4b. Live rerun on an idle computer — 2026-12-03 21:45 (live, paid, 5 runs)

`scripts/phase2_eval.py run phase3 --max-load 2` after stopping stale processes (load 0.14–0.23, 5.25 GB free,
CPU stalls ~0.04 s and memory stalls 0 s per run). Records: `live_rerun_20261203_214556/` (copied from
`eval/phase3_live_rerun_20261203_214556/`). Same plan, tickers, date, analyst (market) and Gemini settings as Phase 2.

| Median of 5 | Phase 2 (`eval/phase2`) | Phase 3 rerun | Change |
|---|---|---|---|
| Latency | 30.20 s | 38.59 s | +28% |
| ↳ waiting for Gemini | 25.63 s | 32.28 s | +26% (Google) |
| ↳ our own time | 5.21 s | **4.29 s** | **−18%** |
| Tokens per run | 31,664 | **25,506** | **−19%** |
| Cost per run | $0.0209 | **$0.0174** | **−17%** |
| Success rate | 5/5 | 5/5 | same |
| Langfuse send | not measured | 0.41–0.61 s | — |

Per run (wall / Gemini / own): 42.27/32.28/9.99 (first run, 2.4 s before the first call; cause not verified),
46.42/42.66/3.76, 32.95/29.02/3.93, 33.24/28.33/4.91, 38.59/34.30/4.29. Two runs used the E1 backup after Gemini
errors (03_NVDA 1 switch, 05_MSFT 5) and finished. Conclusion: our own time and cost are below Phase 2; the total
is higher only because Gemini answered more slowly than on 2026-11-14 (fewer tokens, more time).

## 4c. Phase 2 code vs Phase 3 code, alternating, same evening — 2026-12-03 22:00 (live, paid, 10 runs)

`scripts/phase2_eval.py run p2-vs-p3 --max-load 2`: P2, P3, P2, P3, ... with the Phase 2 benchmark's conditions,
the Phase 2 code at `4cb431e` (as benchmarked 2026-11-14) and the Phase 3 code at `c806c89`, same `.env`, same
package set, idle computer (load 0.07–0.36), one E2 cache per version (each: NVDA cold, warm, warm; AAPL, MSFT
cold). Records: `p2_vs_p3_20261203_220020/`. Gemini was slow for both this evening (~45 s per run).

| Median of 5 | Phase 2 code | Phase 3 code | Change |
|---|---|---|---|
| **Latency** | 54.94 s | **50.19 s** | **−4.75 s (−8.6%)** |
| ↳ waiting for Gemini | 46.50 s | 44.54 s | similar (same Gemini) |
| ↳ our own time | 6.71 s | **4.65 s** | **−31%** |
| Tokens per run | 30,234 | **25,126** | **−17%** |
| Cost per run | $0.0197 | **$0.0173** | **−12%** |
| Success rate | 5/5 | 5/5 | same |

Pairs (P2 → P3 total): NVDA 54.43 → 51.85, 54.94 → 50.19, 56.02 → 52.93; AAPL 36.38 → 45.98 (Gemini 30.6 vs 41.2 s;
own time still 5.83 → 4.80); MSFT 55.15 → 48.95. Phase 3 was faster in 4 of 5 pairs and had lower own time in all 5.
E1 backup switches occurred in both versions (Gemini errors) and every run finished.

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
