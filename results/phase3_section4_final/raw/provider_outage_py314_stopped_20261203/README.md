# Matched environment, stopped during a Gemini outage (2026-12-03 ~10:18 local)

Phase 2 environment (Python 3.14.4, same packages as eval/phase2/manifest.json), Phase 3 tree, plan `phase3`.
01_NVDA FAILED (exit 1, 95.1 s): the primary gemini-3.5-flash-lite AND the E1 backup gemini-3.1-flash-lite both
returned `503 UNAVAILABLE: This model is currently experiencing high demand` (01_NVDA/results/e1_fallback_log.txt).
E1 behaved as designed (tried the backup; the run stopped with a recorded error). 02_NVDA was stopped by hand mid-run.
Not used for the latency comparison; counted in the API spend and in the success-rate denominator discussion.
