#!/usr/bin/env bash
# Mechanical tests for mnemosyne-poke.sh (SessionStart). Fully isolated: MNEMOSYNE_HOME is a temp root with a fake
# kb/mnemosyne, HOME, XDG_STATE_HOME and KB_EVENTS_LOG are temp too. The real kb/mnemosyne is never run.
set -uo pipefail
PASS=0; FAIL=0
ok()  { echo "PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "FAIL: $1"; FAIL=$((FAIL+1)); }

SELF_DIR="$(cd -P "$(dirname "$0")" && pwd)"
HOOKS_DIR="${CLAUDE_HOOKS_DIR:-$SELF_DIR/../hooks}"
HOOK="$(cd "$HOOKS_DIR" && pwd)/mnemosyne-poke.sh"

TMPROOT="$(cd "$(mktemp -d)" && pwd -P)"
STARTED_PIDS=()
cleanup() {
  local pid
  for pid in "${STARTED_PIDS[@]:-}"; do [[ -n "$pid" ]] && kill "$pid" 2>/dev/null; done
  rm -rf "$TMPROOT"
}
trap cleanup EXIT

export HOME="$TMPROOT/home" XDG_STATE_HOME="$TMPROOT/xdg" KB_EVENTS_LOG="$TMPROOT/events.log" FAKE_LOG="$TMPROOT/fake.log"
mkdir -p "$HOME"
unset KB_EVENT_ACTOR KB_SESSION_ID KB_LEARN_CHILD CLAUDECODE KB_EVENTS_TS

# new_root NAME STATUS_BODY SNAPSHOT_BODY: a fake mnemosyne root; the fake wrapper dispatches on its first argument.
new_root() {
  local root="$TMPROOT/$1"
  mkdir -p "$root/kb"
  {
    echo '#!/bin/sh'
    echo 'case "$1" in'
    echo "  status) $2 ;;"
    echo "  snapshot) echo \"\$\$ snapshot \$* child=\${KB_LEARN_CHILD-unset}\" >> \"\$FAKE_LOG\"; $3 ;;"
    echo 'esac'
  } > "$root/kb/mnemosyne"
  chmod 755 "$root/kb/mnemosyne"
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

# ---- one line out, detached snapshot with the right args
ROOT="$(new_root fast 'echo "mnemosyne: reviewer stalled (mnemosyne status)"' 'sleep 3; echo done >> "$FAKE_LOG"')"
: > "$FAKE_LOG"
start=$(now)
OUT="$(MNEMOSYNE_HOME="$ROOT" bash "$HOOK" </dev/null 2>"$TMPROOT/err")"
RC=$?
elapsed=$(( $(now) - start ))
[[ $RC -eq 0 ]] && ok "hook exits 0" || bad "hook exits 0 (rc=$RC)"
[[ $elapsed -le 2 ]] && ok "hook returns at once although the snapshot sleeps 3 s (took ${elapsed}s)" || bad "hook waited for the snapshot (took ${elapsed}s)"
[[ "$OUT" == "mnemosyne: reviewer stalled (mnemosyne status)" ]] && ok "hook prints the status --line output" || bad "hook output: $OUT"
[[ ! -s "$TMPROOT/err" ]] && ok "hook writes nothing to stderr" || bad "stderr: $(cat "$TMPROOT/err")"
if wait_for_log "snapshot --if-stale child=unset" 3; then ok "snapshot started with args --if-stale"; else bad "snapshot did not start: $(cat "$FAKE_LOG")"; fi
snap_pid="$(sed -n 's/^\([0-9][0-9]*\) snapshot .*/\1/p' "$FAKE_LOG" | head -1)"
STARTED_PIDS+=("$snap_pid")
if [[ -n "$snap_pid" ]] && kill -0 "$snap_pid" 2>/dev/null; then ok "the snapshot outlives the hook"; else bad "the snapshot did not survive the hook"; fi
if wait_for_log "^done" 6; then ok "the snapshot ran to its end"; else bad "the snapshot did not finish"; fi
[[ "$(grep -c ' snapshot ' "$FAKE_LOG")" -eq 1 ]] && ok "exactly one snapshot started" || bad "snapshot count: $(grep -c ' snapshot ' "$FAKE_LOG")"

# ---- recursion guard
: > "$FAKE_LOG"
OUT="$(KB_LEARN_CHILD=1 MNEMOSYNE_HOME="$ROOT" bash "$HOOK" </dev/null 2>&1)"; RC=$?
sleep 0.5
[[ $RC -eq 0 && -z "$OUT" ]] && ok "KB_LEARN_CHILD set: silent, exit 0" || bad "child guard output: rc=$RC out=$OUT"
log_has "snapshot" && bad "the guard still started a snapshot" || ok "KB_LEARN_CHILD set: no snapshot started"
OUT="$(KB_LEARN_CHILD= MNEMOSYNE_HOME="$ROOT" bash "$HOOK" </dev/null 2>&1)"; RC=$?
sleep 0.5
[[ $RC -eq 0 && -z "$OUT" ]] && ! log_has "snapshot" && ok "KB_LEARN_CHILD set but empty counts as set" || bad "empty child variable was ignored"

# ---- silent when status prints nothing
ROOT_QUIET="$(new_root quiet 'true' 'true')"
OUT="$(MNEMOSYNE_HOME="$ROOT_QUIET" bash "$HOOK" </dev/null 2>&1)"; RC=$?
[[ $RC -eq 0 && -z "$OUT" ]] && ok "empty status: silent, exit 0" || bad "empty status: rc=$RC out=$OUT"

# ---- exactly one cleaned line
LONG="$(head -c 400 /dev/zero | tr '\0' 'x')"
ROOT_CTL="$(new_root control "printf 'mnemosyne: a\\033[31mred\\033[0m\\007bell\\rcr\\ttab $LONG\\n'; echo second; echo third" 'true')"
OUT="$(MNEMOSYNE_HOME="$ROOT_CTL" bash "$HOOK" </dev/null 2>/dev/null)"
if printf '%s' "$OUT" | LC_ALL=C grep -q '[[:cntrl:]]'; then bad "control characters in the output"; else ok "no control characters in the output"; fi
[[ "$(printf '%s\n' "$OUT" | wc -l | tr -d ' ')" -eq 1 ]] && ok "exactly one line" || bad "line count: $OUT"
[[ ${#OUT} -le 200 ]] && ok "line bounded to 200 characters (${#OUT})" || bad "line too long: ${#OUT}"
case "$OUT" in "mnemosyne: a[31mred[0mbellcrtab"*) ok "printable text kept" ;; *) bad "printable text lost: $OUT" ;; esac

# ---- a stuck status is cut off, the hook still returns and the snapshot still starts
ROOT_SLOW="$(new_root slowstatus 'sleep 5; echo "mnemosyne: late line"' 'echo started >> "$FAKE_LOG"')"
: > "$FAKE_LOG"
start=$(now)
OUT="$(MNEMOSYNE_HOME="$ROOT_SLOW" bash "$HOOK" </dev/null 2>/dev/null)"; RC=$?
elapsed=$(( $(now) - start ))
[[ $RC -eq 0 && $elapsed -le 2 ]] && ok "stuck status: hook returns within 2 s (took ${elapsed}s)" || bad "stuck status: rc=$RC took ${elapsed}s"
[[ -z "$OUT" ]] && ok "stuck status: nothing printed" || bad "stuck status printed: $OUT"
wait_for_log "snapshot --if-stale" 3 && ok "stuck status: the snapshot is still started" || bad "stuck status: no snapshot"

# ---- missing or unusable wrapper. The hook runs from a copy in a tree without kb/mnemosyne, so the fallback to the
# clone it lives in can never reach the real wrapper.
ORPHAN="$TMPROOT/orphan"
mkdir -p "$ORPHAN/adapters/claude/hooks" "$ORPHAN/kb"
cp "$HOOK" "$ORPHAN/adapters/claude/hooks/mnemosyne-poke.sh"
ORPHAN_HOOK="$ORPHAN/adapters/claude/hooks/mnemosyne-poke.sh"
EMPTY="$TMPROOT/nowrapper"
mkdir -p "$EMPTY/kb"
OUT="$(MNEMOSYNE_HOME="$EMPTY" bash "$ORPHAN_HOOK" </dev/null 2>&1)"; RC=$?
[[ $RC -eq 0 ]] && ok "missing wrapper in MNEMOSYNE_HOME: exit 0" || bad "missing wrapper: rc=$RC"
printf '#!/bin/sh\necho x >> "$FAKE_LOG"\n' > "$EMPTY/kb/mnemosyne"; chmod 644 "$EMPTY/kb/mnemosyne"
: > "$FAKE_LOG"
OUT="$(MNEMOSYNE_HOME="$EMPTY" bash "$ORPHAN_HOOK" </dev/null 2>&1)"; RC=$?
sleep 0.3
[[ $RC -eq 0 ]] && ! log_has "x" && ok "non-executable wrapper: exit 0, never run" || bad "non-executable wrapper was used"

# ---- missing wrapper everywhere
OUT="$(MNEMOSYNE_HOME= bash "$ORPHAN_HOOK" </dev/null 2>&1)"; RC=$?
[[ $RC -eq 0 && -z "$OUT" ]] && ok "no kb/mnemosyne anywhere: silent, exit 0" || bad "orphan: rc=$RC out=$OUT"

# ---- failing wrapper, closed stdin, stdin JSON
ROOT_FAIL="$(new_root failing 'echo garbage; exit 7' 'exit 9')"
OUT="$(MNEMOSYNE_HOME="$ROOT_FAIL" bash "$HOOK" </dev/null 2>/dev/null)"; RC=$?
[[ $RC -eq 0 ]] && ok "failing wrapper: hook still exits 0" || bad "failing wrapper: rc=$RC"
OUT="$(MNEMOSYNE_HOME="$ROOT_FAIL" bash -c 'exec 0<&-; bash "$1"' _ "$HOOK" 2>/dev/null)"; RC=$?
[[ $RC -eq 0 ]] && ok "closed stdin: hook still exits 0" || bad "closed stdin: rc=$RC"
BIGJSON="{\"session_id\":\"s\",\"pad\":\"$(head -c 200000 /dev/zero | tr '\0' 'p')\"}"
start=$(now)
OUT="$(printf '%s' "$BIGJSON" | MNEMOSYNE_HOME="$ROOT" bash "$HOOK" 2>/dev/null)"; RC=$?
elapsed=$(( $(now) - start ))
[[ $RC -eq 0 && $elapsed -le 2 ]] && ok "stdin JSON drained without blocking (took ${elapsed}s)" || bad "stdin JSON: rc=$RC took ${elapsed}s"
[[ "$OUT" == "mnemosyne: reviewer stalled (mnemosyne status)" ]] && ok "stdin JSON: line still printed" || bad "stdin JSON output: $OUT"

# ---- wait for every detached fake before cleanup
for ((i = 0; i < 80; i++)); do
  pgrep -f "$TMPROOT" >/dev/null 2>&1 || break
  sleep 0.1
done

echo
echo "Passed: $PASS  Failed: $FAIL"
[[ $FAIL -eq 0 ]]
