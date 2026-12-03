| Measure | Before (HEAD d3426f3) | Before (incl. worker/doctor WIP, 62d2817) | After |
|---|---|---|---|
| functions | 417 | 432 | 563 |
| warnings | 43 | 43 | 0 |
| ccn_gt10 | 42 | 42 | 0 |
| len_gt60 | 7 | 6 | 0 |
| max_ccn | 90 | 62 | 10 |
| max_len | 245 | 172 | 47 |
| avg_ccn | 4.69 | 4.57 | 3.71 |
| nloc | 4545 | 4585 | 4859 |

Per file (lizard -C 10 -L 60 warnings / max CCN / max length):

| File | Before d3426f3 | After |
|---|---|---|
| tradingagents/billing_reconcile.py | 3 / 15 / 31 | 0 / 7 / 19 |
| tradingagents/dashboard/app.py | 5 / 21 / 56 | 0 / 10 / 36 |
| tradingagents/dashboard/jobs.py | 1 / 13 / 43 | 0 / 7 / 43 |
| tradingagents/dashboard/trade.py | 2 / 15 / 70 | 0 / 10 / 27 |
| tradingagents/doctor.py | 1 / 55 / 96 | 0 / 9 / 20 |
| tradingagents/e1_adaptive.py | 2 / 24 / 37 | 0 / 9 / 17 |
| tradingagents/execution/alpaca_paper.py | 2 / 17 / 95 | 0 / 9 / 35 |
| tradingagents/execution/identity.py | 2 / 13 / 29 | 0 / 9 / 23 |
| tradingagents/execution/order_policy.py | 3 / 17 / 49 | 0 / 10 / 34 |
| tradingagents/llm_clients/provider_errors.py | 1 / 15 / 18 | 0 / 7 / 15 |
| tradingagents/mcp_audit.py | 1 / 14 / 25 | 0 / 8 / 25 |
| tradingagents/mcp_read_tools.py | 3 / 19 / 47 | 0 / 10 / 22 |
| tradingagents/mcp_server.py | 5 / 12 / 161 | 0 / 9 / 39 |
| tradingagents/offline_backtest.py | 2 / 18 / 21 | 0 / 8 / 18 |
| tradingagents/run_budget.py | 2 / 13 / 34 | 0 / 10 / 33 |
| tradingagents/service.py | 4 / 27 / 66 | 0 / 10 / 47 |
| tradingagents/worker.py | 4 / 90 / 245 | 0 / 10 / 44 |
