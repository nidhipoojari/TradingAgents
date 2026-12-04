"""cli.main.main ends the process without module teardown, but keeps everything a normal exit does."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

CHILD = """
import atexit, sys, threading, time
import cli.main as m
out = sys.argv[1]
atexit.register(lambda: open(out + ".atexit", "w").write("ran"))
def late():
    time.sleep(0.3)
    open(out + ".thread", "w").write("joined")
threading.Thread(target=late).start()                     # non-daemon: must finish before exit
held = open(out + ".held", "w"); held.write("flushed")   # a buffered file still open (a module global)
print("stdout kept", end="")                              # no newline: still buffered at exit
sys.argv = ["cli.main", *sys.argv[2:]]
m.main()
"""


def _run(tmp_path: Path, *args: str):
    out = tmp_path / "out"
    proc = subprocess.run([sys.executable, "-c", CHILD, str(out), *args], capture_output=True, text=True,
                          cwd=Path(__file__).resolve().parents[1])
    return proc, out


@pytest.mark.unit
@pytest.mark.parametrize(("args", "code"), [(("--help",), 0), (("no-such-command",), 2)])
def test_fast_exit_keeps_the_exit_code_and_what_a_normal_exit_does(tmp_path, args, code):
    proc, out = _run(tmp_path, *args)
    assert proc.returncode == code, proc.stderr
    assert Path(str(out) + ".atexit").read_text() == "ran"
    assert Path(str(out) + ".thread").read_text() == "joined"
    assert Path(str(out) + ".held").read_text() == "flushed"         # as module teardown would flush it
    assert proc.stdout.startswith("stdout kept")


@pytest.mark.unit
@pytest.mark.parametrize(("code", "status"), [(None, 0), (0, 0), (3, 3), ("bad input", 1)])
def test_system_exit_codes_map_as_python_maps_them(code, status, capsys):
    from cli.main import _exit_code

    assert _exit_code(code) == status
    if isinstance(code, str):
        assert "bad input" in capsys.readouterr().err
