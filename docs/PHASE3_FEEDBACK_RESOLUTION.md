# SENG 691 — Phase 3 Professor Feedback Resolution

## 1. Stock-specific performance comparisons

Evidence:
- `eval/phase2/runs.csv`
- `eval/phase2-rerun/runs.csv`
- `scripts/phase2_eval.py`

| Stock | Original Phase 2 | Phase 2 rerun | Reduction |
|---|---:|---:|---:|
| AAPL | 64.233 s | 27.109 s | 57.8% |
| MSFT | 72.293 s | 28.650 s | 60.4% |

These comparisons use the same stock on both sides.
They are Phase 2 versus Phase 2 rerun comparisons, NOT
Phase 1 versus Phase 2 speedups.

AAPL's fallback-log count changed from 4 to 1;
MSFT's changed from 4 to 0. Therefore the reductions
cannot be attributed solely to caching or optimization.

Matched original Phase 1 AAPL/MSFT runtime records were
not located in the inspected evaluation files.
No unsupported Phase 1-to-Phase 2 percentages are claimed.

## 2. E2 cache key and data-provider isolation

Evidence:
- `tradingagents/e2_cache.py`
- `tests/test_e2_vendor_key.py`

Both cache lookup and save use a request key containing
the configured vendor chain. Tool-specific vendor overrides
are also taken into account.

Dedicated regression tests cover switching providers,
tool-level overrides, legacy keys and provider isolation.

The earlier provider-omission issue is fixed in the
current implementation. No further E2 code changes
are required for this feedback.

## 3. E3 Langfuse tracing overhead

Evidence:
- `scripts/phase2_eval.py`
- `tradingagents/e3_cli_hook.py`
- `tradingagents/e3_tracing.py`

The benchmark records full CLI subprocess wall-clock time.
When tracing is configured, the E3 session waits for a
bounded Langfuse flush before saving its summary.

The additional `langfuse_flush_wait_seconds` field now
records the time spent waiting for this bounded flush.
It is populated when a Langfuse client is present.

This metric is NOT a confirmation of remote trace storage.
A timed-out flush may leave exports incomplete.
The previous standalone integration commit `a7ca0a3`
contains additional export-error detection, which is
a separate improvement and has not been incorporated
by this feedback update.

The original saved Phase 2 CSV contains tracing-enabled
runs, but no matching tracing-disabled benchmark was
located in the inspected data. Therefore no new total
tracing overhead percentage is asserted.

A defensible full-overhead benchmark must compare matched
tracing-on and tracing-off runs, including bounded export
waiting, and report export outcomes separately.

Historical results are unchanged by the new metric.

## 4. E1 routing and forced failures

Evidence:
- `PHASE2_CHANGES.md`
- `tests/test_e1_routing.py`
- `eval/forced_failure/runs.csv`

The original Phase 2 documentation describes four offline
E1 routing tests. The current routing test file contains
seven test functions, including timeout, retry-budget,
and sequential failure/recovery scenarios.

These are different development-stage counts.

The saved forced-failure NVDA benchmark records:
- 20 total LLM calls
- 10 observed E3 LLM errors
- 10 E1 fallback log lines
- 60.030 seconds CLI subprocess wall time
- Successful workflow completion

For this recorded run, 10 is the observed LLM-error count.
The fallback log should still be classified by event type
before interpreting every line as a switch.

A claim of 15 forced failures is not supported by this
specific saved benchmark. Any separate experiment with
15 failures must be identified by its own evidence.
Configured LLM-call limits are not observed failure counts.

## F1/F2 preservation

This update does not alter:
- Streamlit dashboard or paper trading logic
- MCP server tools or client registration
- Historical saved analyses or benchmark data
- Alpaca PAPER order records
- Figures 1 through 5

The new E3 timing field affects future E3 summaries only.

## December 2, 2026 — Additional benchmark verification

### AAPL and MSFT: measured Phase 1 versus Phase 2

New benchmark evidence:
- `eval/professor_feedback_20261202_170746/phase1_aapl_msft/runs.csv`
- `eval/phase2/runs.csv`
- `eval/phase2-rerun/runs.csv`

All measurements below are subprocess wall-clock durations.

| Stock | Phase 1 baseline | Original Phase 2 | Phase 2 rerun |
|---|---:|---:|---:|
| AAPL | 25.400 s | 64.233 s | 27.109 s |
| MSFT | 45.745 s | 72.293 s | 28.650 s |

Compared with the newly measured Phase 1 baseline:

- AAPL's original Phase 2 execution was 152.9% slower.
- MSFT's original Phase 2 execution was 58.0% slower.
- AAPL's Phase 2 rerun was 6.7% slower.
- MSFT's Phase 2 rerun was 37.4% faster.

The original Phase 2 executions each recorded four E1
fallback log lines. The corresponding reruns recorded one
for AAPL and zero for MSFT.

These measurements are stock-specific, but the runs are
not identical in model behavior, token usage, and fallback
conditions. The differences must not be interpreted as
causal proof of a particular optimization's effectiveness.

Each newly measured Phase 1 baseline used one execution.
The comparison is therefore descriptive rather than a
statistically robust performance estimate.

### E3: tracing overhead and verified remote delivery

New benchmark evidence:
- `eval/professor_feedback_20261202_170746/tracing_nvda/runs.csv`
- `eval/professor_feedback_20261202_170746/tracing_nvda/01_NVDA/e3/`

The paired NVDA benchmark recorded:

| Measurement | Value |
|---|---:|
| Tracing ON, full CLI runtime | 24.250 s |
| Tracing OFF, full CLI runtime | 21.665 s |
| Observed runtime difference | +2.585 s |
| Observed percentage difference | +11.9% |
| Tracing-ON flush waiting duration | 0.222957 s |
| Langfuse flush status | ok |

The flush-wait measurement includes the time spent waiting
for the bounded exporter flush. It is not, by itself,
the full tracing overhead or proof of remote delivery.

Remote delivery was separately confirmed by inspecting
the corresponding trace in the Langfuse TradingAgents-E3
project on December 2, 2026.

Verified trace details:

- Trace ID: `6b1dad3dd53b093ce7f457200b556fa8`
- Trace start: December 2, 2026, 17:09:26.930
- Trace name: LangGraph
- Source: CLI
- Input: NVDA
- Output action: Buy
- Langfuse trace duration: 18.82 s
- Displayed estimated cost: approximately $0.014
- Displayed usage: approximately 24,000 tokens

The displayed trace duration is not the same as total CLI
wall-clock runtime. The 2.585-second difference between
the two CLI executions includes differences in LLM
execution behavior and other runtime variation.

The two runs produced different recommendations (Buy
versus Hold), and their token usage differed. Accordingly,
the full +11.9% observed difference must not be attributed
solely to Langfuse tracing.

The paired result uses one execution per condition. It
is a preliminary full-run comparison, not a precise
causal estimate of tracing overhead.

### Final feedback disposition

1. E1: The original four routing tests and expanded seven
   routing tests are distinguished. The saved forced-failure
   benchmark records 10 LLM errors and 10 fallback log lines,
   not 15 observed failures for that run.
2. E2: The cache request key contains the provider chain.
   Existing provider-isolation regression tests passed.
3. E3: Flush waiting is explicitly measured; the new trace
   was verified in Langfuse. Full-run timing differences
   are documented with appropriate limitations.
4. Stock-specific performance: AAPL and MSFT now each have
   their own measured Phase 1 baseline, with all original
   Phase 2 and rerun timings disclosed.

### F1/F2 preservation

No changes were made to existing F1/F2 functional
implementations, previously saved analyses, paper trades,
MCP evidence, or Figures 1–5 as part of this documentation
update. Historical benchmark outputs remain unchanged.

## Evidence included in this GitHub submission

The new December 2 benchmark CSV files are included at:

- `docs/evidence/phase1_aapl_msft_20261202.csv`
- `docs/evidence/tracing_nvda_20261202.csv`

These are copies of the original local benchmark CSV files.
The original results and screenshots are preserved.

The E3 flush-wait measurement of 0.222957 seconds was
recorded using local commit `1235367`. GitHub main also
contains the team's E3 flush instrumentation from PR #17;
the two implementations should not be combined blindly.
