#!/usr/bin/env bash
# Mechanical test for the two PostToolUse logs: log-bash-command.sh (command-log.txt)
# and log-tool-calls.sh (tool-audit.log). Both log full shell commands, so the files
# must be mode 600 and rotate to .1..3 through lib/private-log.sh without ever failing
# or blocking the hook. All state lives in a temp dir via COMMAND_LOG / TOOL_AUDIT_LOG.
set -uo pipefail
unset AGENT_HOME MNEMOSYNE_HOME # legacy agent-home
PASS=0; FAIL=0
ok()  { echo "PASS: $1"; PASS=$((PASS+1)); }
bad() { echo "FAIL: $1"; FAIL=$((FAIL+1)); }

HOOKS_DIR="${CLAUDE_HOOKS_DIR:-$HOME/.claude/hooks}"
CMD_HOOK="$HOOKS_DIR/log-bash-command.sh"
AUDIT_HOOK="$HOOKS_DIR/log-tool-calls.sh"

TMPROOT=$(mktemp -d)
cleanup() { rm -rf "$TMPROOT"; }
trap cleanup EXIT

# 4096 is far above any line the tests write, so only the padded files rotate.
MAX=200

mode_of() { ls -ld "$1" | cut -c1-10; }

bash_payload() {
  printf '{"hook_event_name":"PostToolUse","tool_name":"Bash","tool_input":{"command":%s}}' "$(jq -Rn --arg c "$1" '$c')"
}
tool_payload() {
  printf '{"hook_event_name":"PostToolUse","tool_name":%s,"tool_input":{"file_path":"/x"}}' "$(jq -Rn --arg t "$1" '$t')"
}

# run_cmd <log> <command>: the command hook; sets RC
run_cmd() {
  bash_payload "$2" | COMMAND_LOG="$1" CLAUDE_LOG_MAX_BYTES="${MAXB:-4096}" bash "$CMD_HOOK" >/dev/null 2>&1
  RC=$?
}
# run_audit <log> <payload>: the audit hook; sets RC
run_audit() {
  printf '%s' "$2" | TOOL_AUDIT_LOG="$1" CLAUDE_LOG_MAX_BYTES="${MAXB:-4096}" bash "$AUDIT_HOOK" >/dev/null 2>&1
  RC=$?
}
# fill <file> <marker>: replace the file with a marker line padded past MAX
fill() {
  { printf '%s\n' "$2"; head -c $((MAX + 50)) /dev/zero | tr '\0' x; printf '\n'; } > "$1"
}

echo "=== T1: command hook format and mode ==="
LOG="$TMPROOT/t1/command-log.txt"; mkdir -p "$TMPROOT/t1"
run_cmd "$LOG" "echo hello world"
[[ "$RC" -eq 0 ]] && ok "T1a: exit 0" || bad "T1a: rc=$RC"
if grep -Eq '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z: echo hello world$' "$LOG"; then
  ok "T1b: line is '<ISO>: <command>'"
else
  bad "T1b: unexpected content: $(cat "$LOG" 2>/dev/null)"
fi
[[ "$(mode_of "$LOG")" == "-rw-------" ]] && ok "T1c: new file is mode 600" || bad "T1c: mode $(mode_of "$LOG")"

echo ""
echo "=== T2: audit hook formats and mode ==="
LOG="$TMPROOT/t2/tool-audit.log"; mkdir -p "$TMPROOT/t2"
run_audit "$LOG" "$(bash_payload 'ls -l')"
[[ "$RC" -eq 0 ]] && ok "T2a: exit 0 (Bash)" || bad "T2a: rc=$RC"
run_audit "$LOG" "$(tool_payload Edit)"
[[ "$RC" -eq 0 ]] && ok "T2b: exit 0 (Tool)" || bad "T2b: rc=$RC"
TAB=$(printf '\t')
if grep -Eq "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z${TAB}Bash${TAB}ls -l\$" "$LOG"; then
  ok "T2c: Bash line is '<ISO>\\tBash\\t<command>'"
else
  bad "T2c: unexpected content: $(cat "$LOG" 2>/dev/null)"
fi
if grep -Eq "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z${TAB}Tool${TAB}Edit\$" "$LOG"; then
  ok "T2d: other tools log '<ISO>\\tTool\\t<name>'"
else
  bad "T2d: unexpected content: $(cat "$LOG" 2>/dev/null)"
fi
[[ "$(mode_of "$LOG")" == "-rw-------" ]] && ok "T2e: new file is mode 600" || bad "T2e: mode $(mode_of "$LOG")"

echo ""
echo "=== T3: an existing 644 file becomes 600 ==="
for kind in cmd audit; do
  mkdir -p "$TMPROOT/t3"
  LOG="$TMPROOT/t3/$kind.log"
  echo "old line" > "$LOG"; chmod 644 "$LOG"
  if [[ "$kind" == cmd ]]; then run_cmd "$LOG" "echo x"; else run_audit "$LOG" "$(bash_payload 'echo x')"; fi
  if [[ "$(mode_of "$LOG")" == "-rw-------" ]] && grep -q "old line" "$LOG" && [[ "$(wc -l < "$LOG")" -eq 2 ]]; then
    ok "T3: $kind hook fixes mode, keeps old content"
  else
    bad "T3: $kind hook mode $(mode_of "$LOG"), lines $(wc -l < "$LOG")"
  fi
done

echo ""
echo "=== T4: rotation keeps three generations, drops the oldest ==="
for kind in cmd audit; do
  mkdir -p "$TMPROOT/t4"
  LOG="$TMPROOT/t4/$kind.log"
  for i in 1 2 3 4; do
    fill "$LOG" "GEN$i"
    MAXB=$MAX
    if [[ "$kind" == cmd ]]; then run_cmd "$LOG" "echo after-$i"; else run_audit "$LOG" "$(bash_payload "echo after-$i")"; fi
    unset MAXB
    [[ "$RC" -eq 0 ]] || bad "T4: $kind rc=$RC on rotation $i"
  done
  if grep -q '^GEN4$' "$LOG.1" && grep -q '^GEN3$' "$LOG.2" && grep -q '^GEN2$' "$LOG.3" \
     && ! grep -q '^GEN1$' "$LOG" "$LOG.1" "$LOG.2" "$LOG.3"; then
    ok "T4: $kind rotates to .1 .2 .3 and drops the 4th generation"
  else
    bad "T4: $kind generations wrong"
  fi
  [[ ! -e "$LOG.4" ]] && ok "T4: $kind has no .4" || bad "T4: $kind wrote .4"
  if grep -q "after-4" "$LOG" && ! grep -q '^GEN' "$LOG" && [[ "$(wc -l < "$LOG")" -eq 1 ]]; then
    ok "T4: $kind new file holds only the line that triggered the last rotation"
  else
    bad "T4: $kind new file content wrong"
  fi
  modes="$(mode_of "$LOG") $(mode_of "$LOG.1") $(mode_of "$LOG.2") $(mode_of "$LOG.3")"
  [[ "$modes" == "-rw------- -rw------- -rw------- -rw-------" ]] && ok "T4: $kind current and rotated files are 600" || bad "T4: $kind modes: $modes"
  [[ ! -e "$LOG.lock" ]] && ok "T4: $kind leaves no lock behind" || bad "T4: $kind left $LOG.lock"
done

echo ""
echo "=== T5: a rotated 644 file ends up 600 ==="
LOG="$TMPROOT/t5.log"
fill "$LOG" "GEN1"; chmod 644 "$LOG"
MAXB=$MAX run_cmd "$LOG" "echo x"
[[ "$(mode_of "$LOG.1")" == "-rw-------" ]] && ok "T5: .1 is 600" || bad "T5: .1 is $(mode_of "$LOG.1")"

echo ""
echo "=== T6: a fresh lock neither blocks nor fails ==="
LOG="$TMPROOT/t6.log"
fill "$LOG" "GEN1"; mkdir "$LOG.lock"
START=$SECONDS
MAXB=$MAX run_cmd "$LOG" "echo while-locked"
ELAPSED=$((SECONDS - START))
[[ "$RC" -eq 0 && "$ELAPSED" -le 2 ]] && ok "T6a: exit 0, returned in ${ELAPSED}s" || bad "T6a: rc=$RC after ${ELAPSED}s"
grep -q "while-locked" "$LOG" && ok "T6b: line still appended" || bad "T6b: line lost"
[[ ! -e "$LOG.1" ]] && ok "T6c: no rotation under a held lock" || bad "T6c: rotated under a held lock"
[[ -d "$LOG.lock" ]] && ok "T6d: fresh lock left alone" || bad "T6d: fresh lock removed"

echo ""
echo "=== T7: a stale lock is cleared ==="
LOG="$TMPROOT/t7.log"
fill "$LOG" "GEN1"; mkdir "$LOG.lock"
OLD_STAMP=$(date -v-5M +%Y%m%d%H%M 2>/dev/null || date -d '5 minutes ago' +%Y%m%d%H%M)
touch -t "$OLD_STAMP" "$LOG.lock"
MAXB=$MAX run_cmd "$LOG" "echo first"
[[ "$RC" -eq 0 && ! -e "$LOG.lock" ]] && ok "T7a: stale lock removed, exit 0" || bad "T7a: rc=$RC lock present=$([[ -e "$LOG.lock" ]] && echo yes || echo no)"
grep -q "first" "$LOG" && ok "T7b: line appended on the clearing call" || bad "T7b: line lost"
MAXB=$MAX run_cmd "$LOG" "echo second"
[[ -e "$LOG.1" ]] && grep -q '^GEN1$' "$LOG.1" && ok "T7c: next call rotates" || bad "T7c: no rotation after clearing"

echo ""
echo "=== T8: CLAUDE_LOG_MAX_BYTES ==="
LOG="$TMPROOT/t8.log"
fill "$LOG" "GEN1"
MAXB=abc run_cmd "$LOG" "echo x"
[[ ! -e "$LOG.1" ]] && ok "T8a: non-numeric value falls back to the 10 MiB default" || bad "T8a: rotated on a non-numeric cap"
MAXB=08 run_cmd "$LOG" "echo x"
[[ "$RC" -eq 0 && -e "$LOG.1" ]] && ok "T8b: leading-zero value is read as decimal (8 bytes)" || bad "T8b: rc=$RC, .1 exists=$([[ -e "$LOG.1" ]] && echo yes || echo no)"

echo ""
echo "=== T9: nothing to log writes nothing, always exit 0 ==="
LOG="$TMPROOT/t9-cmd.log"
printf '{"tool_name":"Bash","tool_input":{}}' | COMMAND_LOG="$LOG" bash "$CMD_HOOK" >/dev/null 2>&1; RC1=$?
printf '{"tool_name":"Bash","tool_input":{"command":""}}' | COMMAND_LOG="$LOG" bash "$CMD_HOOK" >/dev/null 2>&1; RC2=$?
printf 'not json' | COMMAND_LOG="$LOG" bash "$CMD_HOOK" >/dev/null 2>&1; RC3=$?
[[ "$RC1$RC2$RC3" == "000" && ! -e "$LOG" ]] && ok "T9a: command hook: empty, missing and invalid input write nothing, exit 0" || bad "T9a: rcs $RC1$RC2$RC3, file exists=$([[ -e "$LOG" ]] && echo yes || echo no)"
LOG="$TMPROOT/t9-audit.log"
printf '{"tool_name":"Bash","tool_input":{}}' | TOOL_AUDIT_LOG="$LOG" bash "$AUDIT_HOOK" >/dev/null 2>&1; RC1=$?
printf '{"tool_input":{"command":"x"}}' | TOOL_AUDIT_LOG="$LOG" bash "$AUDIT_HOOK" >/dev/null 2>&1; RC2=$?
printf 'not json' | TOOL_AUDIT_LOG="$LOG" bash "$AUDIT_HOOK" >/dev/null 2>&1; RC3=$?
[[ "$RC1$RC2$RC3" == "000" && ! -e "$LOG" ]] && ok "T9b: audit hook: empty command, missing tool name and invalid input write nothing, exit 0" || bad "T9b: rcs $RC1$RC2$RC3, file exists=$([[ -e "$LOG" ]] && echo yes || echo no)"
run_cmd "$TMPROOT/no-such-dir/command-log.txt" "echo x"
RC1=$RC
run_audit "$TMPROOT/no-such-dir/tool-audit.log" "$(bash_payload 'echo x')"
[[ "$RC1$RC" == "00" ]] && ok "T9c: an unwritable log path still exits 0" || bad "T9c: rcs $RC1$RC"

echo ""
echo "=================================="
echo "RESULT: $PASS passed, $FAIL failed"
echo "=================================="
exit $FAIL
