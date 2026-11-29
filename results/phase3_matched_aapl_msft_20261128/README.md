# Phase 3 vs Phase 2: matched live AAPL and MSFT runs (2026-11-28)

Answers two Phase 2 feedback points:

1. *"To show a speedup for AAPL or MSFT, compare each stock with its own earlier runtime."*
2. *"Include the time needed to send that data to Langfuse if you report the total time tracing adds."*

The Phase 3 code (PR #17, commit 7ffd398) was run live (real Gemini calls), once per stock, with
`scripts/phase2_eval.py run phase2-rerun`. That is the same plan and the same settings as the Phase 2 runs in
`eval/phase2-rerun/`: 2026-10-23, market analyst only, gemini-3.5-flash-lite (backup gemini-3.1-flash-lite),
E2 cache on (cold), E3 tracing on, 1 debate round and 1 risk round. Each stock is compared only with itself.

## 1. Each stock against its own Phase 2 run

| | AAPL Phase 2 | AAPL Phase 3 | MSFT Phase 2 | MSFT Phase 3 |
| --- | --- | --- | --- | --- |
| Run time (process start to exit) | 27.1 s | **25.5 s** | 28.7 s | **31.4 s** |
| LLM calls | 11 | 10 | 10 | 12 |
| Tokens | 25,348 | 26,493 | 30,213 | 31,741 |
| Estimated cost | $0.0177 | $0.0197 | $0.0235 | $0.0247 |
| Calls that failed and went to the backup (E1) | 1 | 0 | 0 | 2 |
| Rating | Overweight | Buy | Hold | Hold |

Phase 2 numbers: `eval/phase2-rerun/runs.csv`.

What this shows: AAPL was 1.6 s faster (6%). MSFT was 2.7 s slower, and the reason is in
`02_MSFT/results/e1_fallback_log.txt`: Gemini refused two calls with a 429 (rate limit), and E1 sent both to the
backup model, which adds a few seconds. The Phase 2 AAPL run had the same thing happen once. With one run per
stock and rate limits that come and go, we read this as **no regression, and no real speedup either**. Phase 3's
goal was to add features without making the agent slower, not to make these runs faster.

The Phase 2 report also listed first attempts of 64.2 s (AAPL) and 72.3 s (MSFT). Those runs had four 429s each
from the free-tier quota. The drop to 27.1 s and 28.7 s came from the quota, not from our code, so it is not a
speedup.

## 2. Total time tracing adds, including the send to Langfuse

| | AAPL | MSFT |
| --- | --- | --- |
| Recording trace data locally (Phase 2 offline measurement, `scripts/e3_overhead_offline.py`) | about 0.013 s | about 0.013 s |
| Final send to Langfuse (`langfuse_flush_seconds` in the E3 summary) | 0.176 s | 1.065 s |
| **Total** | **about 0.19 s** | **about 1.08 s** |
| Share of the run time | 0.7% | 3.4% |
| Send result (`langfuse_flush`) | ok | ok |

The send time depends on the network and on Langfuse, which is why the two runs differ. It is capped at 10 s
(`E3_FLUSH_TIMEOUT_SECONDS`), so a slow Langfuse can never hold up the end of a run for longer than that. The
Langfuse SDK also sends some data in the background while the run is going. That part overlaps with the model
calls and is already inside the run time above; it is not timed separately.

## Files

`runs.csv` and `manifest.json` (harness output; keys appear only as `<set>`), and for each run: `console.log`,
the E3 summary (`e3/*_e3.json`), `token_usage.json`, the run record (`results/runs/*.json`), the E1 fallback log
(MSFT) and `final_trade_decision.md`.
