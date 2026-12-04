#!/usr/bin/env python3
"""Where a CLI run's wall time goes, offline: the live harness's exact command and environment
(scripts/phase2_eval.py, plan "phase3"), with scripted models, offline vendors and a stand-in Langfuse.

Model calls take ~0 s here, so what remains is this program's own time: interpreter start, imports, CLI
set-up before the analysis, the analysis' non-model work, and shutdown after the E3 summary is saved.
No network, no API key, no order.

    python scripts/cli_timeline_offline.py [--reps 3] [--json OUT.json]

Each rep is a fresh process (as in the live harness). Printed per rep (seconds):
  launch->main     interpreter start until this file runs (Python itself, site-packages .pth files)
  main->imported   importing cli.main (and the offline fakes' own imports)
  imported->E3     CLI set-up after import until the E3 session starts (config, prompts, Langfuse client)
  E3 session       the run as E3 measures it (graph build, scripted calls, saving, flush)
  E3 saved->atexit from the E3 summary save to the last atexit handler
  atexit->exit     interpreter teardown after the last atexit handler (threads, module cleanup)
  wall             launch to process exit, measured by the parent
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHILD = r"""
import atexit, json, os, runpy, sys, time
marks = {"main": time.time()}
out = os.environ["TIMELINE_OUT"]
def _last():
    marks["atexit_last"] = time.time()
    with open(out, "w") as fh:
        json.dump(marks, fh)
atexit.register(_last)                     # registered first, so it runs last
sys.path.insert(0, os.getcwd())
from tests import worker_fakes
worker_fakes.scripted()                    # scripted models, offline vendors, stand-in Langfuse
marks["fakes"] = time.time()
import cli.main
marks["imported"] = time.time()
from tradingagents import e3_cli_hook
_from_env, _save = e3_cli_hook.E3Session.from_env.__func__, e3_cli_hook.E3Session.save
def from_env(cls, *a, **k):
    marks.setdefault("e3_start", time.time())
    return _from_env(cls, *a, **k)
def save(self):
    result = _save(self)
    marks.setdefault("e3_saved", time.time())
    return result
e3_cli_hook.E3Session.from_env = classmethod(from_env)
e3_cli_hook.E3Session.save = save
sys.argv = ["cli.main", *json.loads(os.environ["TIMELINE_ARGS"])]
runpy.run_module("cli.main", run_name="__main__", alter_sys=True)
"""


def _env(work: Path) -> dict:
    sys.path.insert(0, str(ROOT / "scripts"))
    import phase2_eval as harness

    env = harness._env(work, work / "cache", harness.PLANS["phase3"]["env"])
    env.update(GOOGLE_API_KEY="offline", LANGFUSE_PUBLIC_KEY="offline", LANGFUSE_SECRET_KEY="offline",
               LANGFUSE_BASE_URL="http://localhost.invalid", WORKER_FAKE_MARKER=os.devnull,
               TIMELINE_ARGS=json.dumps(["--ticker", "NVDA", *harness.CLI_ARGS]))
    return env


def one_run(python: str) -> dict:
    work = Path(tempfile.mkdtemp(prefix="cli_timeline_"))
    env = _env(work)
    env["TIMELINE_OUT"] = str(work / "marks.json")
    launch = time.time()
    proc = subprocess.run([python, "-c", CHILD], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True)
    end = time.time()
    if proc.returncode != 0:
        raise SystemExit(f"run failed ({proc.returncode}):\n{proc.stdout[-3000:]}\n{proc.stderr[-3000:]}")
    m = json.loads((work / "marks.json").read_text())
    return {"launch->main": m["main"] - launch, "main->imported": m["imported"] - m["main"],
            "imported->E3": m["e3_start"] - m["imported"], "E3 session": m["e3_saved"] - m["e3_start"],
            "E3 saved->atexit": m["atexit_last"] - m["e3_saved"], "atexit->exit": end - m["atexit_last"],
            "wall": end - launch}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--python", default=str(ROOT / ".venv" / "bin" / "python"))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    runs = [one_run(args.python) for _ in range(args.reps)]
    keys = list(runs[0])
    print("  ".join(f"{k:>16}" for k in keys))
    for r in runs:
        print("  ".join(f"{r[k]:16.2f}" for k in keys))
    medians = {k: round(statistics.median(r[k] for r in runs), 2) for k in keys}
    print("  ".join(f"{medians[k]:16.2f}" for k in keys), " <- median")
    if args.json:
        args.json.write_text(json.dumps({"runs": runs, "median": medians}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
