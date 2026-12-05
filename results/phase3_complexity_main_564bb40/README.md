# Phase 3 code metrics on main `564bb40` (Section 6.1–6.2 evidence)

Re-measured on 2026-12-04 at `564bb40` (main after PR #28; its code is the same as `36fcdc8`, PR #27).
All evidence here is offline: no live analyses, broker calls or paid LLM API calls were made.

Tools: Lizard 1.26.1 and cloc 2.06, the same versions as `results/phase3_complexity_refactor_20261203/`.

## Scope: 30 new production files

`scope_30_files.txt` = the 29 files in `results/phase3_complexity_refactor_20261203/scope_29_files.txt`
plus `tradingagents/llm_clients/provider_names.py` (added 2026-12-03 in `db354c9`, after the 29-file list
was written). These are exactly the production `.py` files under `tradingagents/` and `cli/` added since the
Phase 2 baseline `aa763f7`. `scripts/phase3_offline_checks.sh` already adds such files to its Lizard scope.

```
cloc $(cat scope_30_files.txt)
lizard -C 10 -L 60 $(cat scope_30_files.txt)              # lizard_full.txt
lizard -C 10 -L 60 -w $(cat scope_30_files.txt)           # lizard_warnings.txt (empty: no warnings)
lizard --csv $(cat scope_30_files.txt)                    # lizard_functions.csv
git diff --numstat aa763f7 564bb40 -- '*.py'              # numstat_aa763f7_564bb40_py.txt
```

## Results

| Measure | Value |
|---|---|
| Files (cloc) | 30: 5,900 code, 1,130 comment, 1,486 blank (19.2% comments to code) |
| Lizard total NLOC / avg NLOC / avg CCN / avg tokens | 5,900 / 8.6 / 3.7 / 86.3 |
| Functions | 573 |
| Warnings (CCN > 10 or length > 60) | 0 |
| Highest CCN | 10 (nine functions) |
| Longest function | 47 lines |

Change since the 2026-12-03 measurement in `results/phase3_perf_20261203/checks/` (30 files, 572 functions,
5,891 NLOC): PR #27 added `BudgetGuard.settle_unrun_calls` (CCN 1, 13 lines) and two lines to
`service._finish_stopped` (CCN 8, 33 NLOC), so +1 function and +9 lines. The refactor before/after
tables (Section 6.3) in `results/phase3_complexity_refactor_20261203/` are unchanged.

## Lines changed in Python files, `aa763f7` → `564bb40`

| Group | Files | Added | Removed |
|---|---:|---:|---:|
| Production (`tradingagents/`, `cli/`) | 48 | 9,747 | 366 |
| Tests (`tests/`) | 56 | 11,383 | 2 |
| Evaluation scripts (`scripts/`, `eval/`) | 11 | 2,156 | 14 |
| **Total** | **115** | **23,286** | **382** |

Not counted above: 27 evidence helper scripts under `results/` (1,824 added lines); `numstat_aa763f7_564bb40_py.txt`
lists all 142 files.

## Tests

Full suite at `36fcdc8` on Python 3.14.4: 2,197 passed, 1 skipped, 1 deselected
(`eval/reproducibility/pr27_summary.txt`). CI is green on `36fcdc8` and `564bb40` (py3.11–3.14, Ruff, clean install).

Note: `eval/code_analysis/` holds the Phase 2-era report (2026-11-14, 7 warnings); it is not the Phase 3 result.
