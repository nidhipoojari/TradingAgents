# Phase 3 offline repair and verification — 2026-12-03

Branch `eval/phase3-section4-final-20261203`, base `31341bc` (Section 4) on `72df251` (PR #22).
**Everything here is offline.** No Gemini, Alpaca, market-data or Langfuse call was made; no order of any
kind was placed or simulated against a real broker (all broker responses are mocked). Evidence labels:
**offline test** (automated, fakes), **offline measured** (real timing of our code, no model),
**replayed** (real per-call Gemini latencies from a saved live run, replayed by scripted models),
**earlier live** (saved runs from before today; not re-run).

Raw evidence: `results/phase3_section4_final/offline_verify_20261203/`.
Checkpoint before any change: branch `backup/section4-checkpoint-20261203-135350` and
`~/Projects/TradingAgents-phase3-feedback-backups/20261203-135350/` (tracked patch, untracked-file tarball).

## 1. Problems found and how each was repaired

| # | Problem (how found) | Root cause | Repair | Verified by |
|---|---|---|---|---|
| 1 | Ruff failed: 4 errors in `tests/worker_fakes.py` (`ruff check .`) | The `Runnable` fix put the import above the stdlib block (I001), left a redundant local import (F401) and an orphaned comment; replay import block unsorted | Module-level `Runnable` import moved into place under its comment; local duplicate removed; imports sorted. The replay complexity refactor is kept unchanged | `ruff check .` passes; worker tests pass |
| 2 | `hang_first_startup` wrote the literal text `hung once\n` with a backslash (code review) | `"hung once\\n"` in the O_EXCL rewrite | Restored `"hung once\n"` | worker tests |
| 3 | **Real defect.** `test_the_mcp_tool_runs_in_a_worker_and_a_timeout_frees_the_server` failed: run slot still held ~11 s after a 1 s MCP timeout (same symptom PR #22 noted as "not proven") | `_Supervisor.start` waited in `WorkerPool.take()` for a cold worker without looking at `cancel`. A cold start takes 4.8–13 s here, so a timeout/cancel during start-up held the server's run slot for the whole start-up plus grace (production: up to 2 × 60 s) | `_Worker.wait_ready` and `WorkerPool.take` accept `cancel`; a cancel ends the wait at once and raises `service.AnalysisCancelled` ("while the worker was starting"); the starting worker is kept as the warm spare (not counted as a failed start). Split into `_poll_ready` / `_startup_message` / `_take_worker` / `_keep_as_spare` to keep CCN ≤ 10 | New regression test `test_a_cancel_while_the_worker_is_starting_frees_the_slot_at_once` **fails on the old code** (waited out start-up, then terminated) and passes on the fix; the MCP test passes |
| 4 | Section 4.1 gaps (review of existing tests) | The dashboard test checked only the rating, not the E1/E2/E3 figures shown; F2 metrics were not compared with the E3 summary or a warm run; no test pinned that each interface reaches `service.run_analysis` | New `tests/test_section4_1_integration.py` (5 tests, assertions on actual outputs vs saved records) | 5 passed |
| 5 | Full suite: `test_a_worker_that_hangs_once_at_startup_is_recovered` failed (both attempts "not ready after 8 s") | Test parameter below measured reality: a healthy replacement worker became ready in 3.9–4.6 s idle but **8.8–14.2 s with every core busy**; the test allowed 8 s | `ready_timeout` 8 → 20 s (still cuts off the hung first worker). Assertions unchanged: one hung start, `replacements == 1`, "not ready after" logged, completed run | passes idle and under full CPU load |
| 6 | `test_a_frozen_worker_is_stopped_by_the_deadline_before_the_watchdog` failed under load | With every core busy the warm worker had not made its first 2 calls within the 4 s deadline (reproduced 3/3: `llm_calls_succeeded 0`), so the run never reached the freeze being tested. Product behaviour was correct | Deadline 4 → 12 s, time bound scales (12+1+6 = 19 s) and is now asserted `< DEFAULT_HEARTBEAT_SECONDS` (30 s). Assertions unchanged | passes idle and 3/3 under full CPU load |

No test was deleted, skipped, deselected or had an assertion removed. No warning filter was added. No
`#lizard forgives` or other suppression exists in scope.

**Not a defect, recorded as found:** the E3 cost is honestly "not available" when a model reports no tokens or
has no price (seen while writing test 4: the shared fixture's scripted models report neither). The new tests use
models that report a name and tokens, as real providers do.

**Intermittency seen, not fully explained:** while I ran the 4.1 tests in parallel with the worker files, two
deadline tests failed once (one of them is #6). Then the whole `test_deadlines_and_limits.py` file: 1 failure in
11 idle runs on the fixed code (failure detail not captured), 0 in 6 on the unfixed code, 6/6 + 3/3 later clean.
#6 is the load-sensitive one and is fixed; the inline 3 s deadline test passed under full load 2/2.

## 2. Files changed

| File | Change |
|---|---|
| `tradingagents/worker.py` | Fix #3 (cancel-aware start-up wait) |
| `tests/worker_fakes.py` | Fixes #1, #2 (keeps the earlier `Runnable` fix and replay refactor) |
| `tests/test_worker.py` | Regression test for #3; #5 timeout with measurements |
| `tests/test_deadlines_and_limits.py` | #6 deadline with measurements |
| `tests/test_section4_1_integration.py` | New: Section 4.1 tests |
| `scripts/phase3_offline_checks.sh` | New: one-command offline verification |
| `results/phase3_section4_final/tests/section_4_3_nodeids.txt` | New: the 4.3 scenario → test map the script runs |
| `results/phase3_section4_final/LIVE_VERIFICATION_PLAN.md` | New: live stage plan (not run) |
| `results/phase3_section4_final/OFFLINE_VERIFICATION_REPORT_20261203.md` | This report |
| `results/phase3_section4_final/offline_verify_20261203/` | Raw evidence (checks, Lizard, CLOC, perf, repeat runs); its `.gitattributes` exempts the byte-exact tool logs from whitespace checks |

Pre-existing uncommitted work was preserved and left as it was (not part of the commit):
`eval/final_validation/`, `results/phase3_section4_final/{BASELINE_POLICY.md,SECTION_4_3_ERROR_HANDLING.md,raw/,
tests/section_4_3_tests.txt}`, `scripts/e3_langfuse_export_bench.py`, `scripts/section4_tables.py`,
`scripts/smoke/live_mcp_f2.py`, `tests/worker_fakes.py.before_*`.

## 3. Test report (final runs: `offline_verify_20261203/checks_final/` and `checks_commit/`)

`scripts/phase3_offline_checks.sh` printed **ALL OFFLINE CHECKS PASSED** (log: `checks_final/run_log.txt`):

| Check | Result |
|---|---|
| Full pytest suite | **2180 passed, 0 failed, 0 errors, 1 skipped, 1 deselected, 20 warnings**, 100 subtests passed (9 min 07 s) |
| Warnings | 20, all `RuntimeWarning: Model '…' is not in the known model list` raised by `warn_if_unknown_model()` (20 test entries, 18 distinct messages); no other warning kind |
| Section 4.1 + 4.3 tests | 62 passed |
| Ruff (`ruff check .`) | All checks passed |
| `git diff --check` | clean |
| Lizard, 29-file scope | 0 warnings |

The committed state was checked again end to end (`checks_commit/`, after a trailing-newline fix and the script's
untracked-file whitespace check were added): **ALL OFFLINE CHECKS PASSED**, again 2180 passed, 0 failed, 1 skipped,
1 deselected, 20 warnings (4 min 48 s). Two consecutive clean full runs.

Totals vs the earlier 2174: +6 tests (the 5 Section 4.1 tests and the start-up cancel regression test).
The run before the last two test repairs (`checks_run1/`) had 1 failure (#5 above); kept as evidence.

## 4. Lizard (Section 6.1–6.3), 29-file scope

Scope = `results/phase3_complexity_refactor_20261203/scope_29_files.txt`; checked to be exactly the production
`.py` files added since the Phase 2 baseline `aa763f7` (no file missing, none extra; the script re-derives this
on every run). `lizard -C 10 -L 60`, Lizard 1.26.1:

| Measure | Before today's fix (31341bc, measured today) | Now |
|---|---|---|
| Functions | 567 | 571 (worker.py: +4 helpers) |
| Warnings (CCN > 10 or length > 60) | 0 | **0** |
| Max CCN | 10 | 10 |
| Max function length | 47 | 47 |
| Avg CCN | 3.7 | 3.7 |
| NLOC (Lizard) / code lines (CLOC) | 5,852 / 5,852 | 5,884 / 5,884 |

Section 6.1–6.3 evidence in `results/phase3_complexity_refactor_20261203/` is untouched.

## 5. Section 4.1 — F1/F2 integration with E1/E2/E3 (offline tests)

| Requirement | Result | Evidence (test) |
|---|---|---|
| F1 E1: fallback events shown | Pass: "E1 backup-model switches" line shows a non-zero backup-call count for a run whose main model fails | `test_section4_1_integration::test_f1_shows_the_e1_e2_e3_figures_the_run_recorded` |
| F1 E2: hits/misses shown | Pass: E2 tile equals `e2_metric_text` of the saved `token_usage.json` (cold: misses > 0) | same |
| F1 E3: per-agent tracing, tokens, latency, cost | Pass: Tokens in/out tiles equal the record; cost line equals `service.e3_cost(summary)` (> 0); per-agent table rows equal the E3 summary (calls, latency, tokens), no "unattributed" | same |
| F1 analysis + paper-trade safety | Pass: sign-in, step-up password, approval box, limit-only order, one order per run; no account → no order controls | `test_phase3_integration::test_dashboard_paper_order_needs_a_signed_in_user`, `::test_dashboard_page_runs_an_analysis_with_e1_e2_e3` |
| F2 `analyze_stock` uses the shared service | Pass: spy on `service.run_analysis` sees `source="mcp"` | `test_section4_1_integration::test_f1_and_f2_reach_service_run_analysis` |
| F2 `get_run_metrics` E1/E2/E3 | Pass over the MCP protocol: E1 backup calls = answer's `model_fallbacks`; E2 cold misses > 0, warm repeat 100% (misses 0); LLM calls, tokens, per-agent = E3 summary and run record; cost = estimate, `actual_billing` None | `test_section4_1_integration::test_f2_get_run_metrics_matches_the_records_of_a_cold_and_a_warm_run`, `test_mcp_read_tools::test_a_real_mcp_run_can_be_read_back_after_it_ends` |
| F2 read-only boundary | Pass: exactly five tools, all `readOnlyHint`, none destructive; `propose_trade` returns a proposal with `read_only: True` | `test_mcp_server::test_the_server_lists_five_read_only_tools`, `test_phase3_data_model` |
| F2 validation, audit, limits | Pass: bad input refused before work; every call audited with outcome; hourly limit; busy refusal; timeout frees the server (fix #3) | §6 rows 10–11; `test_mcp_read_tools::test_every_read_tool_call_is_audited_with_its_outcome`; `test_worker::test_the_mcp_tool_runs_in_a_worker_and_a_timeout_frees_the_server` |
| Shared path: CLI | Pass: CLI entry reaches `service.run_analysis` with `source="cli"` | `test_section4_1_integration::test_the_cli_reaches_service_run_analysis` |
| Shared path: F1 | Pass: `jobs.start_job` (dashboard entry, default runner) reaches it with `source="dashboard"` | `test_section4_1_integration::test_f1_and_f2_reach_service_run_analysis` |
| Shared path: worker (production default) | Pass: default mode is `process`, runner is `run_in_worker`; a real spawned child runs the service and its records match the in-process service | `test_section4_1_integration::test_f1_and_f2_use_the_worker_process_by_default`, `test_worker::test_a_worker_run_matches_the_in_process_service` |

## 6. Section 4.3 — the 12 error scenarios (offline tests, mocked services)

All node IDs: `results/phase3_section4_final/tests/section_4_3_nodeids.txt` (run by the check script).

| # | Scenario | Behaviour verified | Tests |
|---|---|---|---|
| 1 | Invalid ticker | Refused before any work with a message naming it (dashboard, service, MCP); valid but no data → `NO_DATA_AVAILABLE`, no crash | `test_dashboard_input_errors::test_a_bad_ticker_is_refused_with_a_message`, `test_analysis_service::test_a_bad_request_is_refused_before_any_work`, `test_no_data_handling::…sentinel` |
| 2 | Future / invalid date | Refused before any model call ("future", non-YYYY-MM-DD) | `test_analysis_service::test_a_future_date_is_refused`, `test_mcp_server::test_a_bad_request_is_refused` |
| 3 | Gemini 429 / quota | 429 → E1 backup answers and the run completes; daily quota → own `quota_exhausted` category with hint | `test_analysis_service::test_e1_backup_model_answers_through_the_service`, `test_e1_quota_and_providers::test_non_overloads_…`, `test_section4_1_integration::test_f2_…` (main model 429 on every call) |
| 4 | Network unavailable | Both models unreachable → clean `network_unavailable` with hint (Section 4 fix kept); errors never cached by E2 | `test_analysis_service::test_network_down_on_both_models_…`, `test_e1_quota_and_providers::test_an_unreachable_provider_…`, `::test_network_errors_do_not_hide_…`, `test_e2_cache::test_today_and_errors_are_never_cached` |
| 5 | Missing Alpaca credentials | Dashboard loads, analysis works, trade panel off; non-paper config refused | `test_dashboard_logic::test_the_page_renders_without_an_alpaca_account`, `test_alpaca_paper::test_no_ledger_means_no_order`, `::test_configuration_must_be_paper_only` |
| 6 | Alpaca rejects order (mocked) | Recorded as failed in audit log and order ledger, secrets redacted | `test_trade_rejection::test_an_alpaca_refusal_is_recorded_in_both_logs_without_secrets` |
| 7 | Market closed | Market orders refused open or closed (every layer); limit orders allowed and wait for the open | `test_limit_orders_and_identity::test_market_orders_are_refused_at_every_layer`, `::test_a_limit_order_is_allowed_while_the_market_is_closed`, `::test_a_limit_order_placed_after_hours_waits_for_the_open` |
| 8 | Order over max size | Blocked before sending; caller cannot raise cap; cap re-read at submit; broken cap sends nothing | `test_alpaca_paper::test_a_caller_cannot_raise_the_configured_cap`, `::test_the_cap_is_read_at_submission`, `::test_a_broken_cap_setting_sends_nothing` |
| 9 | User rejects trade | Recorded persistently; nothing reaches Alpaca | `test_trade_rejection::test_a_rejection_is_recorded_persistently_and_never_reaches_alpaca` |
| 10 | Invalid MCP input | `invalid request: …` naming the field; nothing run | `test_mcp_error_labels::test_bad_arguments_are_still_an_invalid_request`, `test_mcp_server::test_a_bad_request_is_refused` |
| 11 | MCP rate limit | Over the hourly limit → `rate_limited` before any model call, audited; window frees; busy server refuses at once (Section 4 fix kept) | `test_mcp_server::test_analyses_over_the_hourly_limit_…`, `::test_the_rate_window_frees_a_slot_after_an_hour`, `::test_a_busy_server_refuses_at_once` |
| 12 | Langfuse not configured | E3 off: run completes, cost "unavailable"; E3 on without keys/package: refused at start with how to fix | `test_common_errors::test_e3_without_langfuse_says_how_to_install_it`, `test_e3_cost_reporting::test_tracing_off_is_unavailable`, `test_analysis_service::test_a_service_run_reaches_a_recorded_decision` |

Every scenario already had behaviour-checking tests; reviewed against the code, none needed a product change.
Scenario 7 now also cites the market-order test (the earlier table cited only the limit-order cases).

## 7. Offline performance vs the fixed Phase 2 baseline

Phase 2 figures are not changed or re-measured. Latency, tokens and cost of real Gemini runs **cannot** be
measured offline; they belong to the live stage.

| Item | Phase 2 baseline | Offline result today | Kind |
|---|---|---|---|
| E3 tracing overhead (Phase 2 method, `scripts/e3_overhead_offline.py 50`, 3 reps) | 10–13 ms (reported) | Phase 3 code **30.2 / 34.2 / 38.3 ms** per run; Phase 2 code (`aa763f7`) in the same environment **34.2 / 37.0 / 55.2 ms** | offline measured |
| Start-up: `import cli.main` (warm disk, last 3) | — | Phase 2 5.0–6.0 s; Phase 3 5.0–6.3 s | offline measured |
| Start-up: worker spawn to ready | — | 3.9–4.6 s idle, 8.8–14.2 s all cores busy (~3.7 s is Python + imports; graph imports are the bulk: `yfinance`, `pandas`, `langchain_core`) | offline measured |
| End-to-end, 10 calls, warm worker, E2 cold | 29.6 s median (live) | **24.72 s** median (n=5), non-model 0.59 s; 2026-11-27 same profile: 24.67 s / 0.55 s | replayed |
| E2 warm cache | 100% | 100% hit rate (MCP test); replay non-model time 0.30 s (warm) vs 0.59 s (cold) | offline test / replayed |
| Cold worker penalty | — | +4.1 s median (28.78 s); hidden in production by the pre-warmed spare | replayed |
| E1 recovery | 15/15 (live) | 6/6 replay runs completed via the backup (503 on every primary call: 27.52 s; first 2 calls: 27.55 s, vs 27.53 / 27.48 s on 2026-11-27); MCP/F1/CLI tests recover from 429 on every call | replayed / offline test |
| Tokens and cost accounting | 31,933 tokens, $0.0210 (live) | Accounting verified: displayed and MCP-reported tokens, per-agent figures and cost equal the saved records; cost is labelled an estimate and refused when any successful call lacks tokens or a price | offline test |
| LLM calls | 10 | 10 per replay run (11 when the primary fails once, the failed call counted) | replayed |

Findings:
- **No offline performance regression** was demonstrated. The replayed end-to-end time and its non-model part
  match the 2026-11-27 benchmark within 0.1 s; import time matches the Phase 2 tree.
- The tracing overhead is about 30–38 ms today **for both** Phase 2 and Phase 3 code, so the gap to the reported
  10–13 ms is the environment (machine/package versions), not Phase 3 code. Phase 3 is not slower than Phase 2.
- Worker spawn (~4 s, more under load) is the largest fixed cost; the warm spare already hides it. Cutting it
  means lazy-loading the agent graph's imports, which the worker needs before any analysis anyway; not a safe
  change at this stage, so none was made.
- Earlier live runs (not re-run): the 2026-12-03 matched round (`raw/matched_one_analyst_round1/runs.csv`) had 2
  of 3 NVDA runs fail on provider errors; completed runs took 48.8–92.3 s wall with 10–14 calls and 25,162–27,990
  tokens. The earlier live MCP run 20261202-162829-b8c82429 took 18.7 s, 11 calls, 24,906 tokens, $0.016193.
  These need the live stage to be compared fairly.

## 8. Live verification

Prepared, not run: `results/phase3_section4_final/LIVE_VERIFICATION_PLAN.md`.

## 9. One command to rerun all offline checks

```bash
cd ~/Projects/TradingAgents-phase3-feedback && scripts/phase3_offline_checks.sh
```

Runs Ruff, `git diff --check`, the Lizard scope check (29 files + any new Phase 3 production file), CLOC, Lizard
`-C 10 -L 60`, the Section 4.1 and 4.3 tests, then the full suite with a ≤ 20-warning gate and a check that no
warning other than the known unknown-model one appears. Exit 0 only if all pass. About 10–12 minutes.

## 10. Unresolved issues and external blockers

- **Live numbers (latency, tokens, cost vs Phase 2): blocked by design** until you approve the paid live stage.
- **Timing-sensitive tests:** the worker and deadline tests run real processes against wall-clock bounds. Two
  were fixed above with measurements; one idle failure of the deadlines file (1 in 11 runs) was not captured
  in detail and did not recur in 15 later runs. If CI reports one, rerun once before treating it as a defect.
- **The skip and the deselection** are not new: `tests/test_bedrock_provider.py:74` skips because the optional
  `langchain_aws` (Bedrock) extra is not installed; `tests/test_deepseek_reasoning.py:192` is marked
  `integration` (calls the real DeepSeek API) and is deselected by the project's own `addopts = -m "not integration"`.
- **20 pytest warnings** are all `RuntimeWarning: Model '…' is not in the known model list` from the
  model-configuration tests (pre-existing, unchanged).
- Nothing pushed or merged.
