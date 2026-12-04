#!/usr/bin/env bash
# Phase 3 offline verification in one command: Ruff, git diff --check, CLOC + Lizard (CCN <= 10, length <= 60)
# on every Phase 3 production file, the Section 4.1 and 4.3 tests, then the full pytest suite.
# OFFLINE ONLY: no Gemini, broker, market-data or Langfuse call; no order of any kind.
#
#   scripts/phase3_offline_checks.sh [OUT_DIR]        (default: results/phase3_smoke/offline_checks_<stamp>, git-ignored)
#
# Exit 0 only when every check passes. The Lizard scope is the 29 files in
# results/phase3_complexity_refactor_20261203/scope_29_files.txt plus any production .py file added since the
# Phase 2 baseline (aa763f7) that the list does not name, so a new Phase 3 file cannot slip out of scope.
set -uo pipefail
cd "$(dirname "$0")/.."
PY=${PYTHON:-.venv/bin/python}
OUT=${1:-results/phase3_smoke/offline_checks_$(date +%Y%m%d-%H%M%S)}
mkdir -p "$OUT"
status=0
step() { echo; echo "=== $1"; }
fail() { echo "FAIL: $1"; status=1; }

step "environment"
{ "$PY" -V; "$PY" -m ruff --version; "$PY" -m lizard --version; cloc --version 2>/dev/null || echo "cloc: not installed";
  git rev-parse HEAD; git status --short | wc -l | xargs echo "changed/untracked paths:"; } | tee "$OUT/environment.txt"

step "ruff"
"$PY" -m ruff check . | tee "$OUT/ruff.txt" || fail "ruff"

step "git diff --check (working tree and index against HEAD, plus untracked source files)"
{ git diff --check && git diff --cached --check; } | tee "$OUT/git_diff_check.txt" || fail "git diff --check"
# git diff skips untracked files: check new source files too (a file about to be committed).
# (--no-index always exits 1 against /dev/null, so any --check output is the signal.)
while IFS= read -r new; do
  problems=$(git diff --no-index --check /dev/null "$new")
  [ -z "$problems" ] || { echo "$problems" | tee -a "$OUT/git_diff_check.txt"; fail "whitespace in untracked $new"; }
done < <(git ls-files -o --exclude-standard -- '*.py' '*.sh' '*.md' | grep -v -E '^(results|eval)/|\.before_')

step "Lizard scope"
SCOPE=results/phase3_complexity_refactor_20261203/scope_29_files.txt
{ cat "$SCOPE"
  git diff --name-only --diff-filter=A aa763f7 HEAD -- '*.py' | grep -v -E '^(tests|results|scripts|eval)/'
  git ls-files -o --exclude-standard -- 'tradingagents/*.py' 'tradingagents/**/*.py' 'cli/*.py'
} | sort -u > "$OUT/lizard_scope.txt"
echo "$(wc -l < "$OUT/lizard_scope.txt") files (29 listed + any new Phase 3 production file)"
comm -13 <(sort "$SCOPE") "$OUT/lizard_scope.txt" | sed 's/^/  added to scope: /'
# shellcheck disable=SC2046
if grep -n -E "lizard forgives|#lizard" $(cat "$OUT/lizard_scope.txt"); then fail "Lizard suppression comment found"; fi

step "CLOC (scope)"
# shellcheck disable=SC2046
cloc --quiet $(cat "$OUT/lizard_scope.txt") | tee "$OUT/cloc.txt" || echo "cloc unavailable (not a failure)"

step "Lizard -C 10 -L 60 (warnings only; empty means zero violations)"
# shellcheck disable=SC2046
"$PY" -m lizard -C 10 -L 60 -w $(cat "$OUT/lizard_scope.txt") | tee "$OUT/lizard_warnings.txt"
[ "${PIPESTATUS[0]}" -eq 0 ] && [ ! -s "$OUT/lizard_warnings.txt" ] || fail "Lizard violations"
# shellcheck disable=SC2046
"$PY" -m lizard -C 10 -L 60 $(cat "$OUT/lizard_scope.txt") > "$OUT/lizard_full.txt"
tail -4 "$OUT/lizard_full.txt"

step "Section 4.1 and 4.3 tests (4.3: results/phase3_section4_final/tests/section_4_3_nodeids.txt)"
# shellcheck disable=SC2046
"$PY" -m pytest -q -p no:cacheprovider -rA \
  tests/test_section4_1_integration.py \
  tests/test_phase3_integration.py \
  "tests/test_mcp_read_tools.py::test_a_real_mcp_run_can_be_read_back_after_it_ends" \
  "tests/test_mcp_server.py::test_the_server_lists_five_read_only_tools" \
  "tests/test_worker.py::test_a_worker_run_matches_the_in_process_service" \
  "tests/test_worker.py::test_a_cancel_while_the_worker_is_starting_frees_the_slot_at_once" \
  "tests/test_worker.py::test_the_mcp_tool_runs_in_a_worker_and_a_timeout_frees_the_server" \
  $(grep -v '^#' results/phase3_section4_final/tests/section_4_3_nodeids.txt | sort -u) \
  > "$OUT/section4_tests.txt" 2>&1 || fail "Section 4.1/4.3 tests"
tail -3 "$OUT/section4_tests.txt"

step "full pytest suite (the project's own settings; nothing extra deselected or filtered)"
"$PY" -m pytest -q -p no:cacheprovider -rsxX > "$OUT/pytest_full.txt" 2>&1 || fail "full pytest suite"
tail -3 "$OUT/pytest_full.txt"
warnings=$(grep -oE '[0-9]+ warnings?' "$OUT/pytest_full.txt" | tail -1 | grep -oE '^[0-9]+' || echo 0)
echo "pytest warnings: $warnings (limit 20, the known unknown-model RuntimeWarnings)"
[ "$warnings" -le 20 ] || fail "more than 20 pytest warnings"
grep -E "RuntimeWarning|Warning:" "$OUT/pytest_full.txt" | grep -v "is not in the known model list" | sort | uniq -c \
  > "$OUT/pytest_unexpected_warnings.txt"
[ ! -s "$OUT/pytest_unexpected_warnings.txt" ] || { cat "$OUT/pytest_unexpected_warnings.txt"; fail "unexpected warning kinds"; }

echo
[ $status -eq 0 ] && echo "ALL OFFLINE CHECKS PASSED  ($OUT)" || echo "SOME CHECKS FAILED  ($OUT)"
exit $status
