# Phase 3 matched live runs (2026-12-03, ~22:45 local, Mac)

Same plan conditions as `eval/phase2/`: `scripts/phase2_eval.py run phase3`, market analyst only, trade date 2026-10-23, 1 debate + 1 risk round, gemini-3.5-flash-lite (backup gemini-3.1-flash-lite), E2 cache on (fresh per plan dir: NVDA run 1 cold, runs 2-3 warm), E3 on. Code: main at 69f5334. All 5 runs succeeded (exit 0).

| Measure (NVDA x3) | Phase 2 (`eval/phase2`) | Phase 3 (this folder) |
|---|---|---|
| Median wall time | 29.6 s | 40.0 s |
| Time inside Gemini calls (median) | 24.8 s | 36.7 s |
| Our own code time (wall minus Gemini time, mean) | 4.9 s | 3.6 s |
| Median single-call latency | 2.06 s | 3.38 s |
| Mean tokens | 31,933 | 24,991 (-22%) |
| Mean estimated cost | $0.0210 | $0.0192 |
| Mean LLM calls | 10.3 | 10.3 |
| E2 warm hit rate (runs 2, 3) | 100%, 100% | 80%, 100% |

The longer wall time is all waiting on Gemini. Each call took about 1.6x longer tonight, even though the prompts were shorter. Our own code time went down. Gemini was also returning 503 "high demand" errors and timeouts tonight. E1 switched to the backup model 4 times across 3 runs (see each run's `results/e1_fallback_log.txt`), and every run still finished.

**05_MSFT (648.6 s) is an outlier.** One Market Analyst call to gemini-3.5-flash-lite hung until the 600 s Gemini request timeout (`REQUEST_TIMEOUT_SECONDS` in `tradingagents/llm_clients/google_client.py`, overridable with `TRADINGAGENTS_LLM_TIMEOUT`). E1 then switched to the backup, and the run finished normally. Its other 11 calls took 0.7-10 s. AAPL (52.0 s) and MSFT can be compared to Phase 2's 64.2 s / 72.3 s only with this caveat.
