# Phase 3 complexity refactor (SENG 691, Section 6.3 evidence)

Branch `refactor/phase3-complexity-20261203`, from `d3426f3` (main at #20). Phase 2 baseline: `aa763f7`.
Scope: the 29 new production Python files in `scope_29_files.txt`.
Target: every function in scope has CCN <= 10 and length <= 60 lines, measured with
`lizard -C 10 -L 60` (Lizard 1.26.1). No Lizard warnings were suppressed, no files were excluded
and no `#lizard forgives` comments were added.

**All evidence here is offline.** No live analyses, broker calls, trades or paid LLM API calls were made.

## Results (verified)

| Check | Before (worker/doctor WIP, 62d2817) | After |
|---|---|---|
| Lizard warnings in scope (`-C 10 -L 60`) | 43 | **0** |
| Ruff (`ruff check .`) | All checks passed | All checks passed |
| Full pytest (no warning filters added) | 2156 passed, 1 skipped, 1 deselected, 20 warnings | 2156 passed, 1 skipped, 1 deselected, 20 warnings |

The 20 pytest warnings were already there before the refactor: they are `RuntimeWarning: Model '...' is not
in the known model list` from the model-configuration tests. The skip is `langchain_aws` (Bedrock extra)
not being installed. The deselected test was deselected the same way before the refactor.

See `section_6_3_tables.md` for the before/after tables (overall and per file).
The raw outputs are in `before_head_d3426f3/`, `before_wip/` and `after/`, plus `lizard_<ref>.csv`.

## What changed (behaviour-preserving extractions)

| File | Change |
|---|---|
| worker.py | `_child` split into `_Sender`, `_child_startup`, `_receive_request`, `_call_recorder` and a `_ChildRun` class (checkpoints, heartbeat, cancel listener, run). `run_in_worker` (CCN 62) is now a thin wrapper around a `_Supervisor` class with one method per concern: start-up, cancel-once, deadline, grace/heartbeat termination, a message-dispatch table and cleanup. The checks run in the same order and `_RUN_LOCK` is still released in `finally`. The partial-usage, terminated-E3 and terminate-raise helpers are split into small builders. |
| doctor.py, worker.py (first part) | Your existing uncommitted refactor, committed unchanged as 62d2817. |
| execution/alpaca_paper.py | `submit` split into `_authorize`, `_earlier_receipt`, `_fresh_checks`, `_record_approval_decision` and `_send`, all still running under `_SUBMIT_LOCK` and the ledger lock, in the original order. `_final_cap_check` uses `_request_matches`. Paper-only endpoint check, approval signature, cap re-read, ledger-before-send and the duplicate-ID guard are unchanged. |
| execution/order_policy.py, identity.py | Approval, order, sign-in and session checks split into problem-returning helpers. The messages and their order are unchanged. |
| dashboard/trade.py | `submit` uses an `_Attempt` record plus the helpers `_ensure_open_and_recorded`, `_approve_order` and `_send_to_broker`. Failure categories and decision IDs are unchanged. |
| dashboard/app.py, jobs.py | The Streamlit views are split into panels. A table maps each stopped status to its view. |
| mcp_server.py | `create_server` (161 lines) is split into `_register_analyze_tool`, `_register_read_tools`, `_analyze`, `_analysis_failure` and `_read_tool`. The tool names, signatures, strict pydantic types, annotations and audit lines are unchanged. |
| mcp_read_tools.py, mcp_audit.py | `get_report`, `get_run_metrics`, `propose_trade` and `safe_arguments` are split into helpers. |
| service.py | `error_category` is split into run-level and provider-level checks, with a predicate table. Also split: `config_for_source`, `_prepare_run` and `_record_failure`. |
| e1_adaptive.py, run_budget.py, offline_backtest.py, billing_reconcile.py, provider_errors.py | Decision and accounting logic split into small pure helpers. `BudgetGuard` reserve and trip still happen under `_lock`. |

## Test notes (reported faithfully)

- After each module was refactored, its targeted tests passed (count per area): budget/backtest/E1 317,
  execution 608 and 222, dashboard 239 and 550, MCP 322, service 494, worker 328.
- **Intermittent worker-timing failures.** After the `_Supervisor` change, 2 of 3 runs of the worker test set
  (328 tests) had failures:
  - one run (with `-x`) failed `test_a_cancel_before_the_deadline_stays_a_cancel`;
  - one run had 7 failures, starting with an MCP timeout test whose run slot was still held after 11.5 s, which
    then made the later tests fail as busy. That run took 8m18s, against about 4 minutes normally.
  - The tests that failed passed when run alone (3 of 3 for the deadline test).
  - In the comparison afterwards, the same 328 tests passed on the previous commit (with the old `run_in_worker`)
    and on the refactored tree.
  - The full suite then passed.
  - These look like timing sensitivity under load, but that is **not proven**. Re-running the worker tests a few
    more times (or in CI) before merging is advisable.
- Tooling: a project-local `.venv` (git-ignored) with `.[dev,dashboard,mcp,e3]` + `lizard`.
