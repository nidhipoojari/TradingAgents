# Phase 3 live verification plan (separate stage; NOT run during the offline phase)

**Status: prepared, not executed.** Every step below makes paid Gemini calls (and, for F1, a real browser
session). Run it only after the offline checks pass (`scripts/phase3_offline_checks.sh`) and you approve the
spend. Nothing here places an order: the F1 demo runs with paper trading **off**, and no step submits an order.

The Phase 2 reference values are fixed (see `BASELINE_POLICY.md`) and are **not** rerun or changed:

| Metric | Phase 2 baseline (one-analyst NVDA) |
|---|---|
| Median latency | 29.6 s |
| Mean tokens | 31,933 |
| Mean cost | $0.0210 |
| Mean LLM calls | 10 |
| E1 recovery | 15/15 |
| E2 warm cache hit rate | 100% |
| E3 tracing overhead | 10–13 ms |

## 0. Pre-flight (free)

```bash
cd ~/Projects/TradingAgents-phase3-feedback
scripts/phase3_offline_checks.sh                                    # must print ALL OFFLINE CHECKS PASSED
.venv/bin/python -m tradingagents.doctor                            # keys present, pricing file read, no secrets printed
.venv/bin/python scripts/phase2_eval.py run phase3 --out eval/phase3_live_$(date +%Y%m%d) --dry-run
```

`--dry-run` prints the exact conditions (models, rounds, analysts, E1/E2/E3 settings), the import check and
the cost estimate without calling any API. Confirm the conditions are the ones below before going on.

**Comparable conditions (same as the Phase 2 plan, set by `scripts/phase2_eval.py`, not by your shell):**
one analyst (`market`), date 2026-10-23, 1 debate round + 1 risk round, no checkpoint, same quick/deep model
(`gemini-3.5-flash-lite`) and backup (`gemini-3.1-flash-lite`), `E3_PRICING_JSON=e3_pricing.json`, fresh E2
cache per plan directory (NVDA run 1 cold, runs 2–3 warm). Every run is a fresh `python -m cli.main` process
with an environment built from scratch (only API keys inherited).

## 1. Matched Phase 3 runs vs the Phase 2 baseline (CLI; ~5 analyses, est. ~$0.10)

```bash
OUT=eval/phase3_live_$(date +%Y%m%d)
.venv/bin/python scripts/phase2_eval.py run phase3 --out $OUT            # NVDA x3, AAPL, MSFT
.venv/bin/python scripts/phase2_eval.py summarize $OUT
```

Report per run and as median/mean: wall latency, LLM calls, tokens, E3 estimated cost, E2 hits/misses,
E1 fallback lines. Compare **NVDA** to the Phase 2 row; AAPL and MSFT are reported beside it (Phase 2's plan
ran the same five tickers).

## 2. E3 tracing ON/OFF (~6 analyses on a warm cache, est. ~$0.12)

```bash
.venv/bin/python scripts/phase2_eval.py run tracing --out ${OUT}_tracing --cache-from $OUT
.venv/bin/python scripts/phase2_eval.py summarize ${OUT}_tracing
```

Alternates tracing on/off for NVDA x3 each. Live end-to-end difference is dominated by Gemini variance; the
tracing code's own cost is the offline figure (`scripts/e3_overhead_offline.py`). Report both, labelled.

## 3. E1 fallback observation (1 analysis, est. ~$0.02)

```bash
.venv/bin/python scripts/phase2_eval.py run forced-failure --out ${OUT}_forced
```

The main model is a name that does not exist, so every call must recover through the backup. Pass = the
run completes and `e1_fallback_log.txt` records the switches. (Phase 2: 15/15 recovered.)

## 4. F2 MCP demonstration (1 analysis, est. ~$0.02)

```bash
.venv/bin/python scripts/smoke/live_mcp_f2.py --approve-live-llm --out ${OUT}_mcp --ticker NVDA --date 2026-10-23
```

One `analyze_stock` through the real FastMCP server (worker process, E1/E2/E3 on), then `get_run_metrics`
and `propose_trade` (a proposal only: no tool can place an order). Optional: repeat from Claude Code's MCP
client and record the run ID.

## 5. F1 dashboard demonstration (1 analysis, est. ~$0.02)

```bash
/path/to/playwright-venv/bin/python scripts/smoke/live_dashboard.py --approve-live-llm
```

Headless Streamlit, paper trading off, per-run limits on; clicks Run once, captures the terminal state, the
E1/E2/E3 panel and a screenshot. Never retries.

## Labelling and failure handling

- Label every number **live** (this stage) vs **offline/replayed** (the offline phase). Never mix them.
- A run that fails because of the provider (503 overload, 429 quota, timeouts at Google) is kept on disk,
  labelled **external provider error** with its error category, and excluded from the latency/token means
  with the exclusion stated. Do not rerun to replace it silently; a rerun is reported alongside.
- If Phase 3 is slower than 29.6 s median, attribute before changing code: compare `e3_llm_busy_seconds`
  (provider time) with wall time minus busy time (our code + data). Only the second part can be a code
  regression. Check E1 fallback lines (backup retries add latency), E2 hit rate (cold data fetches), and the
  package versions (`pip freeze` diff against Phase 2's environment).
- Fix only a demonstrated code regression, rerun the offline checks, then re-measure. Phase 2 figures stay as
  they are.
- Never print or save API keys: the scripts redact; do not `cat .env` or echo key variables.
