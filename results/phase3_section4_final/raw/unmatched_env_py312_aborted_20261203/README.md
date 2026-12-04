# NOT the matched benchmark: environment mismatch, stopped on purpose (2026-12-03)

Started with a venv created on 2026-12-03 (Python 3.12.16, langfuse 4.18.0, google-genai 3.7.0). Phase 2 ran on
Python 3.14.4 with langfuse 5.2.0 and google-genai 3.3.0 (see eval/phase2/manifest.json). Stopped once that was
found. Runs 01-03 (NVDA) completed; 04_AAPL was killed mid-run and has no result. runs.csv/manifest.json were never
written (the script writes them at the end). Kept as evidence: these runs also saw Gemini 503 "high demand" and
per-call latencies of 7-14 s (see each run's e3/*.json per_call).
