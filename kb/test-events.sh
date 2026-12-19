#!/usr/bin/env bash
# test-events.sh: tests for kb-events.sh (bash) and kb_events.py (once per Python interpreter).
# Everything runs in a temp dir; the real events log is never touched.
# Usage: bash test-events.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd -P)"
REAL_MONITOR="${XDG_STATE_HOME:-$HOME/.local/state}/mnemosyne/monitor"

snap () {
  [[ -e "$REAL_MONITOR" ]] || { echo absent; return; }
  find "$REAL_MONITOR" -type f -exec cksum {} + | sort
}
REAL_BEFORE=$(snap)

BASE=$(mktemp -d)
trap 'rm -rf "$BASE"' EXIT
mkdir -p "$BASE/home"

unset KB_EVENT_ACTOR KB_SESSION_ID KB_LEARN_CHILD CLAUDECODE KB_EVENTS_TS KB_EVENTS XDG_STATE_HOME
export HOME="$BASE/home" PYTHONDONTWRITEBYTECODE=1
export KB_EVENTS_TS=2026-01-02T03:04:05Z

PASS=0
TOTAL=0
SEQ=0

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

mode () { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }
newlog () { SEQ=$((SEQ + 1)); export KB_EVENTS_LOG="$BASE/t$SEQ/mon/events.log"; }
field () { tail -n 1 "$KB_EVENTS_LOG" | awk -F'\t' -v n="$1" '{print $n}'; }
nfields () { tail -n 1 "$KB_EVENTS_LOG" | awk -F'\t' '{print NF}'; }
present () { if [[ -e $1 ]]; then echo present; else echo absent; fi; }

# Sourced under set -euo pipefail on purpose: the library must not break the caller.
# shellcheck source=kb-events.sh
. "$SCRIPT_DIR/kb-events.sh"

newlog
kb_event push session ok 12 3 "a,b:p" hello
check "defaults row" $'2026-01-02T03:04:05Z\t1\tpush\tsession\tcli\t-\t-\t-\t-\tok\t12\t3\ta,b:p\thello' "$(cat "$KB_EVENTS_LOG")"

newlog
kb_event hook kb.sh skipped 0 0 "" "" "sess/ion-1234567890" "ag ent" proj claude monitor
check "all fields set" $'2026-01-02T03:04:05Z\t1\thook\tkb.sh\tmonitor\tclaude\tsession-1234\tagent\tproj\tskipped\t0\t0\t-\t-' "$(cat "$KB_EVENTS_LOG")"

newlog
kb_event search $'a\tb\rc' ok $'1\t2' $'3\n4' $'s\tl\nug,x\x01y' $'d\r\x01\x7f\te\nf' $'s\ti\nd' $'a\x01g' $'p\tr' $'h\nx'
check "control chars: one row" 1 "$(wc -l <"$KB_EVENTS_LOG" | tr -d ' ')"
check "control chars: 14 fields" 14 "$(nfields)"
check "control chars: detail" "d    e f" "$(field 14)"
check "control chars: slugs" "s,l,ug,x,y" "$(field 13)"
check "control chars: kind" "a b c" "$(field 4)"

newlog
long=$(printf 'x%.0s' $(seq 1 200))
manyslugs=$(printf 's%s,' $(seq 1 60))
kb_event push rule ok 0 0 "$manyslugs" "$long" "$long" "$long"
check "detail capped at 120" 120 "$(field 14 | awk '{print length($0)}')"
check "50 slugs max" 50 "$(field 13 | awk -F, '{print NF}')"
check "session capped at 12" xxxxxxxxxxxx "$(field 7)"
check "agent capped at 12" xxxxxxxxxxxx "$(field 8)"
kb_event push rule ok 0 0 'a/b:p, c$d  e:p ::p' x
check "slugs cleaned, :p kept" "ab:p,cd,e:p" "$(field 13)"
kb_event push rule ok 007 -5 "" x
check "ms/n numbers" "7 0" "$(field 11) $(field 12)"
kb_event push rule ok 1.5 9999999999999999999 "" x
check "bad numbers are 0" "0 0" "$(field 11) $(field 12)"

actor_case () {
  local label=$1 expected=$2 setup=$3 explicit=${4:-}
  newlog
  ( eval "$setup"; kb_event hook x ok 0 0 "" "" "" "" "" "" "$explicit" )
  check "actor: $label" "$expected" "$(field 5)"
}
actor_case "default is cli" cli ':'
actor_case "session id means agent" agent 'export KB_SESSION_ID=s1'
actor_case "learn child (set, empty) means reviewer" reviewer 'export KB_SESSION_ID=s1 KB_LEARN_CHILD='
actor_case "KB_EVENT_ACTOR beats the rest" monitor 'export KB_SESSION_ID=s1 KB_LEARN_CHILD=1 KB_EVENT_ACTOR=monitor'
actor_case "invalid KB_EVENT_ACTOR falls through" agent 'export KB_SESSION_ID=s1 KB_EVENT_ACTOR=bogus'
actor_case "explicit arg beats env" hook 'export KB_EVENT_ACTOR=monitor' hook

newlog
( export CLAUDECODE=1 KB_SESSION_ID=abc/def; kb_event hook x ok )
check "harness and session defaults" "claude abcdef" "$(field 6) $(field 7)"

newlog
kb_event nope x ok
kb_event push x nope
kb_event push x ok 0 0 "" "" "" "" "" "" nope
kb_event push
kb_event
check "invalid enums or missing args record nothing" absent "$(present "$BASE/t$SEQ")"

for um in 000 022; do
  newlog
  ( umask "$um"; kb_event hook x ok )
  check "umask $um: dir 700 file 600" "700 600" "$(mode "$(dirname "$KB_EVENTS_LOG")") $(mode "$KB_EVENTS_LOG")"
done

newlog
( export KB_EVENTS=off; kb_event hook x ok )
check "KB_EVENTS=off writes nothing" absent "$(present "$BASE/t$SEQ")"

: >"$BASE/afile"
export KB_EVENTS_LOG="$BASE/afile/events.log"
err=$( { kb_event hook x ok; } 2>&1 )
check "parent is a file: silent, survives set -e" "" "$err"
mkdir -p "$BASE/ro" && chmod 500 "$BASE/ro"
export KB_EVENTS_LOG="$BASE/ro/sub/events.log"
err=$( { kb_event hook x ok; } 2>&1 )
check "read-only dir: silent, survives set -e" "" "$err"
chmod 700 "$BASE/ro"

ln -s "$SCRIPT_DIR" "$BASE/lnk"
for target in "$ROOT/kb/x-events-test/events.log" "$BASE/lnk/y-events-test/events.log"; do
  export KB_EVENTS_LOG=$target
  kb_event hook x ok
  check "log inside the clone is refused: ${target#"$BASE/"}" absent "$(present "$(dirname "$target")")"
done

unset KB_EVENTS_LOG
mkdir -p "$BASE/h1" "$BASE/xdg"
default="$BASE/h1/.local/state/mnemosyne/monitor/events.log"
( export HOME="$BASE/h1"; kb_event hook x ok )
check "default path, XDG_STATE_HOME unset" present "$(present "$default")"
rm -rf "$BASE/h1/.local"
( export HOME="$BASE/h1" XDG_STATE_HOME=""; kb_event hook x ok )
check "default path, XDG_STATE_HOME empty" present "$(present "$default")"
( export HOME="$BASE/h1" XDG_STATE_HOME="$BASE/xdg"; kb_event hook x ok )
check "default path, XDG_STATE_HOME set" present "$(present "$BASE/xdg/mnemosyne/monitor/events.log")"

bashes=(/bin/bash)
other=$(command -v bash || true)
if [[ -n $other && $(realpath "$other" 2>/dev/null || echo "$other") != "$(realpath /bin/bash 2>/dev/null || echo /bin/bash)" ]]; then
  bashes+=("$other")
fi
for b in "${bashes[@]}"; do
  ms=$("$b" -c '. "$1"; kb_now_ms' x "$SCRIPT_DIR/kb-events.sh")
  if [[ $ms =~ ^[0-9]{13,}$ ]]; then ms=digits; fi
  check "kb_now_ms digits under $b" digits "$ms"
done

run_python () {
  local py=$1 out
  if out=$(cd "$SCRIPT_DIR" && KB_EVENTS_LOG="$BASE/py/events.log" "$py" -W error::DeprecationWarning -m unittest test_kb_events 2>&1); then
    check "unittest under $py ($("$py" -V 2>&1))" 0 0
  else
    echo "$out"
    check "unittest under $py" 0 1
  fi
}
run_python python3
if [[ -x /usr/bin/python3 && $(command -v python3) != /usr/bin/python3 ]]; then
  run_python /usr/bin/python3
fi
check "real log dir unchanged" "$REAL_BEFORE" "$(snap)"

echo
echo "$PASS/$TOTAL passed"
[[ $PASS -eq $TOTAL ]]
