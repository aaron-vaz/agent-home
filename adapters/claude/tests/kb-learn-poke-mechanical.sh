#!/usr/bin/env bash
# Mechanical tests for kb-learn-poke.sh (SessionStart). Fully isolated: AGENT_HOME is a temp root with an empty
# kb/search-kb.sh and a fake kb/kb-learn, HOME and the state dir are temp too. The real kb-learn is never run:
# a real run would use the reviewer token and cost money.
set -uo pipefail
PASS=0; FAIL=0
ok()  { echo "PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "FAIL: $1"; FAIL=$((FAIL+1)); }

SELF_DIR="$(cd -P "$(dirname "$0")" && pwd)"
HOOKS_DIR="${CLAUDE_HOOKS_DIR:-$SELF_DIR/../hooks}"
HOOK="$(cd "$HOOKS_DIR" && pwd)/kb-learn-poke.sh"

TMPROOT="$(cd "$(mktemp -d)" && pwd -P)"
STARTED_PIDS=()
cleanup() {
  local pid
  for pid in "${STARTED_PIDS[@]:-}"; do [[ -n "$pid" ]] && kill "$pid" 2>/dev/null; done
  rm -rf "$TMPROOT"
}
trap cleanup EXIT

export HOME="$TMPROOT/home" KB_LEARN_STATE="$TMPROOT/state" FAKE_LOG="$TMPROOT/fake.log"
mkdir -p "$HOME"
unset KB_LEARN_CHILD KB_LEARN_PYTHON AGENT_EVALS_CONFIG_DIR KB_ROOT

# new_root NAME STATUS_BODY RUN_BODY: a fake agent-home root; the fake wrapper dispatches on its first argument.
new_root() {
  local root="$TMPROOT/$1"
  mkdir -p "$root/kb"
  : > "$root/kb/search-kb.sh"
  {
    echo '#!/bin/sh'
    echo 'case "$1" in'
    echo "  status) $2 ;;"
    echo "  run) echo \"\$\$ run \$* child=\${KB_LEARN_CHILD-unset}\" >> \"\$FAKE_LOG\"; $3 ;;"
    echo 'esac'
  } > "$root/kb/kb-learn"
  chmod 755 "$root/kb/kb-learn"
  echo "$root"
}

now() { date +%s; }
log_has() { [[ -f "$FAKE_LOG" ]] && grep -q "$1" "$FAKE_LOG"; }
wait_for_log() {  # PATTERN SECONDS
  local i
  for ((i = 0; i < $2 * 10; i++)); do
    log_has "$1" && return 0
    sleep 0.1
  done
  return 1
}

# ---- fast return, output, detached child
ROOT="$(new_root fast 'echo "kb-learn: 2 proposals waiting (kb-learn review list)"; echo "kb-learn: reviewer token expires in 5 days (kb-learn token set)"' 'sleep 4; echo done >> "$FAKE_LOG"')"
: > "$FAKE_LOG"
start=$(now)
OUT="$(AGENT_HOME="$ROOT" bash "$HOOK" </dev/null 2>"$TMPROOT/err")"
RC=$?
elapsed=$(( $(now) - start ))
[[ $RC -eq 0 ]] && ok "hook exits 0" || bad "hook exits 0 (rc=$RC)"
[[ $elapsed -le 2 ]] && ok "hook returns at once although the run sleeps 4 s (took ${elapsed}s)" || bad "hook waited for the run (took ${elapsed}s)"
EXPECTED=$'kb-learn: 2 proposals waiting (kb-learn review list)\nkb-learn: reviewer token expires in 5 days (kb-learn token set)'
[[ "$OUT" == "$EXPECTED" ]] && ok "hook prints the status --line output" || bad "hook output: $OUT"
[[ ! -s "$TMPROOT/err" ]] && ok "hook writes nothing to stderr" || bad "stderr: $(cat "$TMPROOT/err")"
if wait_for_log "run --if-due child=unset" 3; then ok "the run was started with --if-due and no child variable"; else bad "the run did not start"; fi
child_pid="$(sed -n 's/^\([0-9][0-9]*\) run .*/\1/p' "$FAKE_LOG" | head -1)"
STARTED_PIDS+=("$child_pid")
if [[ -n "$child_pid" ]] && kill -0 "$child_pid" 2>/dev/null; then ok "the child outlives the hook"; else bad "the child did not survive the hook"; fi
if wait_for_log "^done" 8; then ok "the child ran to its end"; else bad "the child did not finish"; fi
[[ "$(grep -c ' run ' "$FAKE_LOG")" -eq 1 ]] && ok "exactly one run started" || bad "run count: $(grep -c ' run ' "$FAKE_LOG")"

# ---- recursion guard
: > "$FAKE_LOG"
OUT="$(KB_LEARN_CHILD=1 AGENT_HOME="$ROOT" bash "$HOOK" </dev/null 2>&1)"; RC=$?
sleep 0.5
[[ $RC -eq 0 && -z "$OUT" ]] && ok "KB_LEARN_CHILD set: silent, exit 0" || bad "child guard output: rc=$RC out=$OUT"
log_has "run" && bad "the guard still started a run" || ok "KB_LEARN_CHILD set: no run started"
OUT="$(KB_LEARN_CHILD= AGENT_HOME="$ROOT" bash "$HOOK" </dev/null 2>&1)"; RC=$?
sleep 0.5
[[ $RC -eq 0 && -z "$OUT" ]] && ! log_has "run" && ok "KB_LEARN_CHILD set but empty counts as set" || bad "empty child variable was ignored"

# ---- missing or unusable wrapper
EMPTY="$TMPROOT/nowrapper"
mkdir -p "$EMPTY/kb"; : > "$EMPTY/kb/search-kb.sh"
OUT="$(AGENT_HOME="$EMPTY" bash "$HOOK" </dev/null 2>&1)"; RC=$?
[[ $RC -eq 0 && -z "$OUT" ]] && ok "missing wrapper: silent, exit 0" || bad "missing wrapper: rc=$RC out=$OUT"
printf '#!/bin/sh\necho x >> "$FAKE_LOG"\n' > "$EMPTY/kb/kb-learn"; chmod 644 "$EMPTY/kb/kb-learn"
: > "$FAKE_LOG"
OUT="$(AGENT_HOME="$EMPTY" bash "$HOOK" </dev/null 2>&1)"; RC=$?
sleep 0.3
[[ $RC -eq 0 && -z "$OUT" ]] && ! log_has "x" && ok "non-executable wrapper: silent, never run" || bad "non-executable wrapper was used"

# ---- a failing wrapper never fails the hook
ROOT_FAIL="$(new_root failing 'echo garbage; exit 7' 'exit 9')"
OUT="$(AGENT_HOME="$ROOT_FAIL" bash "$HOOK" </dev/null 2>/dev/null)"; RC=$?
[[ $RC -eq 0 ]] && ok "failing wrapper: hook still exits 0" || bad "failing wrapper: rc=$RC"
OUT="$(AGENT_HOME="$ROOT_FAIL" bash -c 'exec 0<&-; bash "$1"' _ "$HOOK" 2>/dev/null)"; RC=$?
[[ $RC -eq 0 ]] && ok "closed stdin: hook still exits 0" || bad "closed stdin: rc=$RC"

# ---- no control characters, at most two lines, bounded length
LONG="$(head -c 400 /dev/zero | tr '\0' 'x')"
ROOT_CTL="$(new_root control "printf 'kb-learn: a\\033[31mred\\033[0m\\007bell\\rcr\\ttab\\n'; echo second; echo third; echo $LONG" 'true')"
OUT="$(AGENT_HOME="$ROOT_CTL" bash "$HOOK" </dev/null 2>/dev/null)"
if printf '%s' "$OUT" | LC_ALL=C grep -q '[[:cntrl:]]'; then bad "control characters in the output"; else ok "no control characters in the output"; fi
[[ "$(printf '%s\n' "$OUT" | wc -l | tr -d ' ')" -eq 2 ]] && ok "at most two lines" || bad "line count: $OUT"
case "$OUT" in "kb-learn: a[31mred[0mbellcrtab"*) ok "printable text kept" ;; *) bad "printable text lost: $OUT" ;; esac

# ---- a stuck status is cut off, the hook still returns and the poke still happens
ROOT_SLOW="$(new_root slowstatus 'sleep 5; echo "kb-learn: late line"' 'echo started >> "$FAKE_LOG"')"
: > "$FAKE_LOG"
start=$(now)
OUT="$(AGENT_HOME="$ROOT_SLOW" bash "$HOOK" </dev/null 2>/dev/null)"; RC=$?
elapsed=$(( $(now) - start ))
[[ $RC -eq 0 && $elapsed -le 3 ]] && ok "stuck status: hook returns within 3 s (took ${elapsed}s)" || bad "stuck status: rc=$RC took ${elapsed}s"
[[ -z "$OUT" ]] && ok "stuck status: nothing printed" || bad "stuck status printed: $OUT"
wait_for_log "run --if-due" 3 && ok "stuck status: the run is still poked" || bad "stuck status: no poke"

echo
echo "Passed: $PASS  Failed: $FAIL"
[[ $FAIL -eq 0 ]]
