#!/usr/bin/env bash
# test-learn-eval.sh: offline tests for the kb-learn recall eval, once per interpreter.
# A fake claude on PATH, a fake token and a fake HOME: no network, no spend. Not part of test-learn.sh.
# Usage: bash test-learn-eval.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WRAPPER="$SCRIPT_DIR/kb-learn-eval"

unset KB_LEARN_STATE XDG_STATE_HOME KB_LEARN_PYTHON AGENT_EVALS_CONFIG_DIR KB_ROOT KB_LEARN_CHILD KB_LEARN_TEST KB_LEARN_NOW MNEMOSYNE_HOME AGENT_HOME # legacy agent-home
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

BASE=$(mktemp -d)
trap 'rm -rf "$BASE"' EXIT

PASS=0
FAIL=0
PY=""
OUT=""
ERR=""
RC=0

ok () { PASS=$((PASS + 1)); echo "ok   [$PY] $1"; }
bad () { FAIL=$((FAIL + 1)); echo "FAIL [$PY] $1"; }

check () {
  local label=$1
  shift
  if "$@"; then ok "$label"; else bad "$label"; fi
}

contains () { [[ "$1" == *"$2"* ]]; }

# run ARGS...: sets OUT, ERR and RC; never aborts the suite.
run () {
  RC=0
  OUT=$(KB_LEARN_PYTHON="$PY" "$WRAPPER" "$@" 2>"$WORK/err") || RC=$?
  ERR=$(cat "$WORK/err")
}

expect () {
  if [[ "$RC" -eq "$2" ]]; then ok "$1"; else bad "$1 (rc=$RC, want $2, stderr: $ERR)"; fi
}

run_suite () {
  PY=$1
  WORK="$BASE/$(basename "$PY")-$RANDOM"
  mkdir -p "$WORK/home" "$WORK/bin" "$WORK/config"
  export HOME="$WORK/home" AGENT_EVALS_CONFIG_DIR="$WORK/config"
  echo "== interpreter: $PY ($("$PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])'))"

  if "$PY" -I "$SCRIPT_DIR/learn/evals/tests/test_recall.py" >"$WORK/unit.out" 2>&1; then
    ok "recall unittest suite ($(grep -E '^Ran ' "$WORK/unit.out"))"
  else
    bad "recall unittest suite"
    cat "$WORK/unit.out"
  fi

  if "$PY" -I "$SCRIPT_DIR/learn/evals/tests/test_judge_eval.py" >"$WORK/judge-unit.out" 2>&1; then
    ok "judge eval unittest suite ($(grep -E '^Ran ' "$WORK/judge-unit.out"))"
  else
    bad "judge eval unittest suite"
    cat "$WORK/judge-unit.out"
  fi

  # A claude that records every call: the plan and the refusals below must never start it.
  printf '#!/bin/sh\necho called >> "%s/called"\ncat > /dev/null\nexit 9\n' "$WORK" > "$WORK/bin/claude"
  chmod 755 "$WORK/bin/claude"
  local saved_path="$PATH"
  export PATH="$WORK/bin:$PATH"

  run list
  expect "list exits 0" 0
  check "list shows a dev positive case" contains "$OUT" "dev-no-sudo-in-scripts"
  check "list shows a holdout negative case" contains "$OUT" "hold-status-chat-short"
  check "list shows 36 cases" [ "$(printf '%s\n' "$OUT" | grep -c -E ' (dev|holdout) ')" = 36 ]

  run run
  expect "the plan exits 0" 0
  check "the plan counts 36 calls" contains "$OUT" "18 cases x 3 runs = 54 calls"
  check "the plan shows the worst case" contains "$OUT" "worst-case cost: USD 27.00"
  check "the plan says it is a plan" contains "$OUT" "plan only"
  run run --runs 1 --case dev-no-sudo-in-scripts
  check "a case selection shrinks the plan" contains "$OUT" "1 cases x 1 runs = 1 calls"
  run judge cases
  expect "judge cases exits 0" 0
  check "judge cases lists 20 cases" [ "$(printf '%s\n' "$OUT" | grep -c -E ' (dev|holdout) ')" = 20 ]
  run judge run
  expect "the judge plan exits 0" 0
  check "the judge plan counts 30 calls" contains "$OUT" "10 cases x 3 runs = 30 calls"
  check "the judge plan shows the worst case" contains "$OUT" "worst-case cost: USD 15.00"
  run judge run --split holdout
  expect "judge holdout without --yes exits 2" 2
  check "judge holdout warning on stderr" contains "$ERR" "final measurement only"
  run judge run --yes --split all
  expect "a judge plan over the spend cap exits 2" 2
  check "the spend cap is named" contains "$ERR" "over the spend cap"
  run judge run --yes
  expect "judge --yes without a token exits 2" 2
  check "the judge missing token is named" contains "$ERR" "token file missing"
  run run --split holdout
  expect "holdout without --yes exits 2" 2
  check "holdout warning on stderr" contains "$ERR" "final measurement only"
  run run --case hold-status-chat-short
  expect "a holdout case without --yes exits 2" 2
  run run --split nonsense
  expect "a bad split exits 1" 1
  run run --runs 0
  expect "zero runs exits 1" 1
  run run --model "x y"
  expect "a bad model exits 1" 1
  run run --case no-such-case
  expect "an unknown case exits 1" 1
  run run --yes --config-dir "$SCRIPT_DIR/learn/evals/should-not-exist"
  expect "a config dir inside the repo exits 2" 2
  check "no config dir was created in the repo" [ ! -e "$SCRIPT_DIR/learn/evals/should-not-exist" ]
  run run --yes
  expect "--yes without a token exits 2" 2
  check "the missing token is named" contains "$ERR" "token file missing"
  check "no plan or refusal started claude" [ ! -e "$WORK/called" ]
  check "no results were written" [ ! -e "$WORK/config/results" ]
  export PATH="$saved_path"
  unset AGENT_EVALS_CONFIG_DIR
}

run_suite python3
if [[ -x /usr/bin/python3 && "$(command -v python3)" != /usr/bin/python3 ]]; then
  run_suite /usr/bin/python3
fi

echo
echo "$PASS/$((PASS + FAIL)) passed"
[[ "$FAIL" -eq 0 ]]
