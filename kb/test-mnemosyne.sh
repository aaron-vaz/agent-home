#!/usr/bin/env bash
# test-mnemosyne.sh: unit tests for kb/health (health.py, cli.py, html.py) and the kb/mnemosyne wrapper,
# once per Python interpreter. Everything runs in a temp dir; the real monitor dir is never touched.
# Usage: bash test-mnemosyne.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd -P)"
REAL_MONITOR="${XDG_STATE_HOME:-$HOME/.local/state}/mnemosyne/monitor"

snap () {
  [[ -d "$REAL_MONITOR" ]] || { echo absent; return; }
  ls -A "$REAL_MONITOR"
  find "$REAL_MONITOR" -type f -exec shasum {} + | sort
}
REAL_BEFORE=$(snap)

BASE=$(mktemp -d)
trap 'rm -rf "$BASE"' EXIT
mkdir -p "$BASE/home"

unset KB_EVENT_ACTOR KB_SESSION_ID KB_LEARN_CHILD CLAUDECODE KB_EVENTS_TS KB_EVENTS
export HOME="$BASE/home" XDG_STATE_HOME="$BASE/state" KB_EVENTS_LOG="$BASE/state/mnemosyne/monitor/events.log"
export PYTHONDONTWRITEBYTECODE=1

PASS=0
TOTAL=0

check () {
  local label=$1 expected=$2 actual=$3
  TOTAL=$((TOTAL + 1))
  if [[ "$expected" == "$actual" ]]; then
    PASS=$((PASS + 1))
    echo "ok   $label"
  else
    echo "FAIL $label"
    printf '  expected: %q\n  actual:   %q\n' "$expected" "$actual"
  fi
}

run_python () {
  local py=$1 out
  if out=$(cd "$SCRIPT_DIR" && "$py" -B -W error::DeprecationWarning -m unittest discover -s health/tests -t . 2>&1); then
    check "unittest under $py ($("$py" -V 2>&1))" 0 0
    echo "$out" | tail -n 3
  else
    echo "$out"
    check "unittest under $py" 0 1
  fi
}
run_python python3
if [[ -x /usr/bin/python3 && $(command -v python3) != /usr/bin/python3 ]]; then
  run_python /usr/bin/python3
fi
check "real monitor dir unchanged" "$REAL_BEFORE" "$(snap)"

echo
echo "$PASS/$TOTAL passed"
[[ $PASS -eq $TOTAL ]]
