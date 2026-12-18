#!/usr/bin/env bash
# test-learn.sh: unit and end-to-end tests for kb-learn, once per interpreter.
# Everything runs in a temp dir with a fake HOME, state dir and transcripts root.
# Usage: bash test-learn.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
KB_LEARN="$SCRIPT_DIR/kb-learn"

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

# check LABEL CMD...: ok when the command succeeds.
check () {
  local label=$1
  shift
  if "$@"; then ok "$label"; else bad "$label"; fi
}

contains () { [[ "$1" == *"$2"* ]]; }
lacks () { [[ "$1" != *"$2"* ]]; }
mode_of () { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }

# run ARGS...: sets OUT, ERR and RC; never aborts the suite.
run () {
  RC=0
  OUT=$(KB_LEARN_PYTHON="$PY" "$KB_LEARN" "$@" 2>"$WORK/err") || RC=$?
  ERR=$(cat "$WORK/err")
}

# expect LABEL RC: asserts the exit code of the last run.
expect () {
  if [[ "$RC" -eq "$2" ]]; then ok "$1"; else bad "$1 (rc=$RC, want $2, stderr: $ERR)"; fi
}

json_get () { "$PY" -I -c 'import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1]))' "$1"; }

write_fixtures () {
  local alpha="$ROOT/-work-alpha" beta="$ROOT/-work-beta" gamma="$ROOT/-work-gamma"
  mkdir -p "$alpha" "$beta" "$gamma"
  cat > "$alpha/s1.jsonl" <<'EOF'
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:00Z","message":{"role":"user","content":"tell me about the quokka sanctuary"}}
{"type":"assistant","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:05Z","message":{"role":"assistant","content":[{"type":"thinking","thinking":"hidden zebrafish thought"},{"type":"text","text":"The quokka lives near a lighthouse."},{"type":"tool_use","name":"GrepTool","input":{"q":"inputcrab"}}]}}
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:06Z","message":{"role":"user","content":[{"type":"tool_result","content":"resultbody pelican"}]}}
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:07Z","isSidechain":true,"message":{"role":"user","content":"sidechainword walrus"}}
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:08Z","isMeta":true,"message":{"role":"user","content":"metaword ibex"}}
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:09Z","isCompactSummary":true,"message":{"role":"user","content":"compactword heron"}}
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:10Z","message":{"role":"user","content":"<system-reminder>reminderword otter</system-reminder>visible marmot"}}
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:11Z","message":{"role":"user","content":"<local-command-stdout>localoutput badger</local-command-stdout>after command"}}
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:12Z","message":{"role":"user","content":"\u001b[31mredtext \u001b[0m and \u0007belltext"}}
{not json at all
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:13Z","origin":{"kind":"human"},"message":{"role":"user","content":"typedword capybara"}}
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:14Z","origin":{"kind":"task-notification"},"message":{"role":"user","content":"<task-notification>reportword capybara</task-notification>"}}
{"type":"user","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T10:00:15Z","turnOrigin":"sdk","promptSource":"sdk","message":{"role":"user","content":"headlessword capybara"}}
EOF
  cat > "$beta/s2.jsonl" <<'EOF'
{"type":"user","sessionId":"aaaa2222-0000","cwd":"/work/beta","timestamp":"2026-04-01T09:00:00Z","message":{"role":"user","content":"the lighthouse keeper drinks caf\u00e9 and reads na\u00efve \u65e5\u672c\u8a9e notes"}}
{"type":"assistant","sessionId":"aaaa2222-0000","cwd":"/work/beta","timestamp":"2026-04-01T09:00:02Z","message":{"role":"assistant","content":"A reply about the keeper."}}
EOF
  local long
  long=$(head -c 25000 /dev/zero | tr '\0' 'w')
  printf '{"type":"user","sessionId":"cccc3333-0000","cwd":"/work/gamma","timestamp":"2026-05-01T09:00:00Z","message":{"role":"user","content":"%s"}}\n' "$long" > "$gamma/s3.jsonl"
}

run_suite () {
  PY=$1
  WORK="$BASE/$(basename "$PY")-$RANDOM"
  HOME_DIR="$WORK/home"
  ROOT="$HOME_DIR/.claude/projects"
  STATE="$WORK/state"
  mkdir -p "$ROOT"
  export HOME="$HOME_DIR" KB_LEARN_STATE="$STATE"
  echo "== interpreter: $PY ($("$PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])'))"

  if "$PY" -I "$SCRIPT_DIR/learn/tests/test_learn.py" >"$WORK/unit.out" 2>&1; then
    ok "unittest suite ($(grep -E '^Ran ' "$WORK/unit.out"))"
  else
    bad "unittest suite"
    cat "$WORK/unit.out"
  fi

  if "$PY" -I "$SCRIPT_DIR/learn/tests/test_paths.py" >"$WORK/paths.out" 2>&1; then
    ok "paths unittest suite ($(grep -E '^Ran ' "$WORK/paths.out"))"
  else
    bad "paths unittest suite"
    cat "$WORK/paths.out"
  fi

  if "$PY" -I "$SCRIPT_DIR/learn/tests/test_review.py" >"$WORK/review.out" 2>&1; then
    ok "reviewer unittest suite ($(grep -E '^Ran ' "$WORK/review.out"))"
  else
    bad "reviewer unittest suite"
    cat "$WORK/review.out"
  fi

  if "$PY" -I "$SCRIPT_DIR/learn/tests/test_decide.py" >"$WORK/decide.out" 2>&1; then
    ok "review command unittest suite ($(grep -E '^Ran ' "$WORK/decide.out"))"
  else
    bad "review command unittest suite"
    cat "$WORK/decide.out"
  fi

  if "$PY" -I "$SCRIPT_DIR/learn/tests/test_judge.py" >"$WORK/judge.out" 2>&1; then
    ok "judge unittest suite ($(grep -E '^Ran ' "$WORK/judge.out"))"
  else
    bad "judge unittest suite"
    cat "$WORK/judge.out"
  fi

  if "$PY" -I "$SCRIPT_DIR/learn/tests/test_run.py" >"$WORK/run.out" 2>&1; then
    ok "run unittest suite ($(grep -E '^Ran ' "$WORK/run.out"))"
  else
    bad "run unittest suite"
    cat "$WORK/run.out"
  fi

  if "$PY" -I "$SCRIPT_DIR/learn/tests/test_notify.py" >"$WORK/notify.out" 2>&1; then
    ok "notify unittest suite ($(grep -E '^Ran ' "$WORK/notify.out"))"
  else
    bad "notify unittest suite"
    cat "$WORK/notify.out"
  fi

  if "$PY" -I "$SCRIPT_DIR/learn/tests/test_notify_setup.py" >"$WORK/notify-setup.out" 2>&1; then
    ok "notify setup unittest suite ($(grep -E '^Ran ' "$WORK/notify-setup.out"))"
  else
    bad "notify setup unittest suite"
    cat "$WORK/notify-setup.out"
  fi

  if "$PY" -I "$SCRIPT_DIR/learn/tests/test_token.py" >"$WORK/token.out" 2>&1; then
    ok "token unittest suite ($(grep -E '^Ran ' "$WORK/token.out"))"
  else
    bad "token unittest suite"
    cat "$WORK/token.out"
  fi

  if "$PY" -I "$SCRIPT_DIR/learn/tests/test_schedule.py" >"$WORK/schedule.out" 2>&1; then
    ok "schedule unittest suite ($(grep -E '^Ran ' "$WORK/schedule.out"))"
  else
    bad "schedule unittest suite"
    cat "$WORK/schedule.out"
  fi

  write_fixtures
  local repo_before repo_after

  run status
  expect "status before any index" 0
  check "status says no index" contains "$OUT" "index: none yet"
  run search quokka
  expect "search before index exits 2" 2

  run index
  expect "index exits 0" 0
  check "index counts 3 files" contains "$OUT" "files: 3"
  check "malformed line counted" contains "$OUT" "malformed_lines: 1"
  check "sidechain, meta and compact skipped" contains "$OUT" "skipped_records: 3"
  check "state dir mode 700" [ "$(mode_of "$STATE")" = 700 ]
  check "db mode 600" [ "$(mode_of "$STATE/index.db")" = 600 ]

  run index
  check "unchanged index reindexes 0" contains "$OUT" "files_reindexed: 0"
  check "unchanged index counts 3 unchanged" contains "$OUT" "files_unchanged: 3"

  run search quokka
  expect "search finds a word" 0
  check "hit shows the project" contains "$OUT" "/work/alpha"
  run search quokka --json
  check "json hit has the full key set" [ "$(printf '%s' "$OUT" | json_get 'sorted(d[0].keys())')" = "['idx', 'origin', 'project', 'role', 'session_id', 'snippet', 'ts']" ]
  run search '"quokka sanctuary"'
  check "quoted phrase works" contains "$OUT" "aaaa1111"
  run search '"sanctuary quokka"'
  expect "reversed phrase finds nothing, exit 0" 0
  check "no-result message on stderr" contains "$ERR" "No results"
  check "no-result stdout is empty" [ -z "$OUT" ]

  local word
  for word in pelican zebrafish inputcrab walrus ibex heron otter badger; do
    run search "$word"
    check "dropped content is not searchable: $word" [ -z "$OUT" ]
  done
  run search GrepTool
  check "tool name is searchable" contains "$OUT" "aaaa1111"
  run show aaaa1111
  check "show lists the tool name" contains "$OUT" "[tools: GrepTool]"
  check "show keeps text next to a stripped reminder" contains "$OUT" "visible marmot"
  check "show keeps text after local-command output" contains "$OUT" "after command"
  check "show drops reminder text" lacks "$OUT" "otter"

  run search "café"
  check "unicode word is searchable" contains "$OUT" "aaaa2222"
  run search "日本語"
  check "CJK word is searchable" contains "$OUT" "aaaa2222"
  run search redtext --json
  check "ANSI-wrapped text is searchable" contains "$OUT" "redtext"
  check "search output has no ESC" lacks "$OUT" "$(printf '\033')"
  run search belltext
  check "search output has no BEL" lacks "$OUT" "$(printf '\007')"
  run show aaaa1111
  check "show output has no ESC" lacks "$OUT" "$(printf '\033')"
  check "show output has no BEL" lacks "$OUT" "$(printf '\007')"

  local query
  for query in '"' 'a OR b' 'NEAR(a b)' '(' ')' 'text:foo' '*' '^' '"unclosed' 'quokka AND' 'NOT' "'" '-x' '{a}'; do
    run search "$query"
    if [[ "$RC" -le 1 ]] && ! contains "$ERR" "Traceback"; then ok "query is safe: $query"; else bad "query is safe: $query (rc=$RC)"; fi
  done
  run search '('
  expect "punctuation-only query is a usage error" 1

  run search lighthouse --json
  check "lighthouse has 2 hits" [ "$(printf '%s' "$OUT" | json_get 'len(d)')" = 2 ]
  run search lighthouse --project beta --json
  check "project filter" [ "$(printf '%s' "$OUT" | json_get 'len(d)')" = 1 ]
  run search lighthouse --since 2026-03-15 --json
  check "since filter" [ "$(printf '%s' "$OUT" | json_get 'd[0]["project"]')" = /work/beta ]
  run search lighthouse --role assistant --json
  check "role filter" [ "$(printf '%s' "$OUT" | json_get 'd[0]["role"]')" = assistant ]
  run search capybara --json
  check "default search skips machine user turns" [ "$(printf '%s' "$OUT" | json_get 'len(d)')" = 1 ]
  run search capybara --role user --json
  check "--role user means human user turns" [ "$(printf '%s' "$OUT" | json_get 'd[0]["origin"]')" = human ]
  run search capybara --include-machine --json
  check "--include-machine adds machine user turns" [ "$(printf '%s' "$OUT" | json_get 'sorted(h["origin"] for h in d)')" = "['human', 'machine', 'machine']" ]
  run search reportword
  check "default search hides a task notification" [ -z "$OUT" ]
  run search reportword --include-machine
  check "machine hit is labelled" contains "$OUT" "user (machine)"
  run search lighthouse --limit 1 --json
  check "limit caps hits" [ "$(printf '%s' "$OUT" | json_get 'len(d)')" = 1 ]

  run show aaaa2222
  expect "show by prefix" 0
  check "show prints the turns" contains "$OUT" "A reply about the keeper."
  run show aaaa1111 --turn 3 --context 0
  check "show --context 0 prints one turn" [ "$(printf '%s\n' "$OUT" | grep -c '^#')" = 1 ]
  run show aaaa1111 --turn 3 --context 1
  check "show --context 1 prints three turns" [ "$(printf '%s\n' "$OUT" | grep -c '^#')" = 3 ]
  run show aaaa
  expect "ambiguous prefix exits 1" 1
  check "ambiguous prefix lists matches" contains "$ERR" "aaaa2222"
  run show zzzz
  expect "unknown session exits 1" 1

  run show cccc3333
  check "text is capped at 20000" [ "$(printf '%s\n' "$OUT" | awk '{ if (length($0) > m) m = length($0) } END { print m }')" = 20000 ]

  run status
  expect "status exits 0" 0
  check "status counts turns" contains "$OUT" "turns: "
  check "status counts human user turns" contains "$OUT" "user_human: "
  check "status counts machine user turns" contains "$OUT" "user_machine: 3"
  check "status counts unmarked user turns" contains "$OUT" "user_unmarked: "
  check "status shows the state dir" contains "$OUT" "state_dir: "

  run search --bogus x
  expect "bad option exits 1" 1
  run search quokka --limit 0
  expect "--limit 0 exits 1" 1
  run search quokka --since 2026-13-45
  expect "bad --since exits 1" 1
  run
  expect "no subcommand exits 1" 1

  local alpha_file="$ROOT/-work-alpha/s1.jsonl"
  printf '%s\n' '{"type":"assistant","sessionId":"aaaa1111-0000","cwd":"/work/alpha","timestamp":"2026-03-01T11:00:00Z","message":{"role":"assistant","content":"appended wombat"}}' >> "$alpha_file"
  run index
  check "appended file reindexed 1" contains "$OUT" "files_reindexed: 1"
  run search wombat
  check "appended text is found" contains "$OUT" "aaaa1111"
  rm "$ROOT/-work-beta/s2.jsonl"
  run index
  check "deleted file removed" contains "$OUT" "files_removed: 1"
  run search keeper
  check "deleted file text is gone" [ -z "$OUT" ]
  run index --full
  check "--full reindexes everything" contains "$OUT" "files_reindexed: 2"

  local over="$ROOT/-work-gamma/big.jsonl"
  printf '%s\n' '{"type":"user","sessionId":"dddd4444-0000","cwd":"/work/gamma","timestamp":"2026-05-02T09:00:00Z","message":{"role":"user","content":"beforeline"}}' > "$over"
  head -c 9000000 /dev/zero | tr '\0' x >> "$over"
  printf '\n%s\n' '{"type":"user","sessionId":"dddd4444-0000","cwd":"/work/gamma","timestamp":"2026-05-02T09:00:01Z","message":{"role":"user","content":"afterline"}}' >> "$over"
  run index
  expect "oversized line does not fail the index" 0
  check "oversized line counted" contains "$OUT" "oversized_lines: 1"
  run search afterline
  check "text after the oversized line is indexed" contains "$OUT" "dddd4444"

  local odd="$ROOT/-work-gamma/odd.jsonl"
  local n
  for n in $(seq 1 120); do printf '%s\n' '{"kind":"other","payload":"yyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyyy"}'; done > "$odd"
  run index
  expect "unknown-schema file makes index exit 2" 2
  check "unreadable path is listed" contains "$ERR" "odd.jsonl"
  run status
  check "status lists the unreadable path" contains "$OUT" "unreadable_path: "
  rm "$odd" "$over"
  run index
  expect "index is clean again after removal" 0

  # The reviewer: a fake claude on PATH, a fake token and a temp KB. No network, no real claude.
  local bindir="$WORK/bin" evals_dir="$WORK/evals-config" kb_dir="$WORK/kb"
  mkdir -p "$bindir" "$evals_dir" "$kb_dir/entries/rules" "$kb_dir/private/rules"
  "$PY" -I - "$WORK/envelope.json" <<'PYEOF'
import json, sys
proposals = [{
    "type": "feedback", "title": "Answer quokka questions with the sanctuary", "slug": "quokka-sanctuary-answers",
    "description": "When asked about quokkas", "why": "The person asked about it first.",
    "how_to_apply": "Mention the sanctuary.", "suggested_store": "public",
    "evidence": [{"turn": 1, "quote": "tell me about the quokka sanctuary"}]}]
with open(sys.argv[1], "w") as fh:
    json.dump({"is_error": False, "subtype": "success", "result": json.dumps(proposals)}, fh)
PYEOF
  printf '#!/bin/sh\ncat > /dev/null\ncat "%s"\n' "$WORK/envelope.json" > "$bindir/claude"
  chmod 755 "$bindir/claude"
  local saved_path="$PATH"
  export PATH="$bindir:$PATH" AGENT_EVALS_CONFIG_DIR="$evals_dir" KB_ROOT="$kb_dir"

  run propose aaaa1111 --dry-run
  expect "propose --dry-run exits 0" 0
  check "dry-run prints numbered human turns" contains "$OUT" "[turn 1] human:"
  check "dry-run drops machine user turns" lacks "$OUT" "reportword"
  check "dry-run reports sizes on stderr" contains "$ERR" "input_chars"
  check "dry-run stages nothing" [ ! -e "$STATE/proposals" ]
  check "dry-run records nothing" [ ! -e "$STATE/reviewed.json" ]
  run propose aaaa1111
  expect "propose without a token exits 2" 2
  check "missing token is named" contains "$ERR" "token file missing"
  check "missing token records nothing" [ ! -e "$STATE/reviewed.json" ]
  printf 'fake-token-value\n' > "$evals_dir/claude-token"
  chmod 644 "$evals_dir/claude-token"
  run propose aaaa1111
  expect "propose with a loose token file exits 2" 2
  check "loose token file asks for chmod 600" contains "$ERR" "chmod 600"
  chmod 600 "$evals_dir/claude-token"
  run propose aaaa1111
  expect "propose exits 0" 0
  check "propose reports one proposal" contains "$OUT" "proposals: 1"
  check "staged file exists" [ -f "$STATE/proposals/aaaa1111-0000/1.json" ]
  check "staged file mode 600" [ "$(mode_of "$STATE/proposals/aaaa1111-0000/1.json")" = 600 ]
  check "staging dir mode 700" [ "$(mode_of "$STATE/proposals/aaaa1111-0000")" = 700 ]
  check "reviewed.json mode 600" [ "$(mode_of "$STATE/reviewed.json")" = 600 ]
  run propose aaaa1111
  check "second propose is already reviewed" contains "$OUT" "status: already_reviewed"
  run status
  check "status counts the proposal" contains "$OUT" "proposals_pending: 1"
  check "status counts the reviewed session" contains "$OUT" "sessions_reviewed: 1"
  printf '#!/bin/sh\ncat > /dev/null\nexit 3\n' > "$bindir/claude"
  run propose aaaa1111 --force
  expect "a failing claude exits 2" 2
  check "failing claude is named in one line" contains "$ERR" "claude failed (exit 3)"
  check "failing claude keeps the old proposal" [ -f "$STATE/proposals/aaaa1111-0000/1.json" ]
  run propose cccc3333
  check "a short session is skipped" contains "$OUT" "status: skipped"
  run propose aaaa1111 --model "x y"
  expect "a bad --model exits 1" 1
  run propose zzzz
  expect "propose on an unknown session exits 1" 1

  # The judge: the same fake claude answers with a judge envelope. It annotates and nothing else changes.
  "$PY" -I - "$WORK/judge-envelope.json" <<'PYEOF'
import json, sys
answer = {"verdict": "drop", "reason": "one_off", "ref_slug": None, "note": "applies to one session",
          "confidence": "high", "leak": False, "revision": None}
with open(sys.argv[1], "w") as fh:
    json.dump({"is_error": False, "subtype": "success", "result": json.dumps(answer)}, fh)
PYEOF
  local staged_sum
  staged_sum=$(cksum < "$STATE/proposals/aaaa1111-0000/1.json")
  printf '#!/bin/sh\ncat > /dev/null\ncat "%s"\n' "$WORK/judge-envelope.json" > "$bindir/claude"
  run judge --dry-run
  expect "judge --dry-run exits 0" 0
  check "judge --dry-run names the proposal" contains "$OUT" "would judge aaaa1111-1"
  check "judge --dry-run prints the worst-case spend" contains "$OUT" "worst_case_spend: 1 calls, USD 0.50"
  check "judge --dry-run writes no judgments" [ ! -e "$STATE/judgments.json" ]
  run judge aaaa1111-1
  expect "judge exits 0" 0
  check "judge prints id, verdict, reason and confidence" contains "$OUT" "aaaa1111-1  drop  one_off  high"
  check "judge prints the spend" contains "$OUT" "spend: 1 calls, worst case USD 0.50"
  check "judgments.json mode 600" [ "$(mode_of "$STATE/judgments.json")" = 600 ]
  check "judge leaves the staged file byte-identical" [ "$(cksum < "$STATE/proposals/aaaa1111-0000/1.json")" = "$staged_sum" ]
  check "judge writes no decision" [ ! -e "$STATE/decisions.json" ]
  check "judge writes nothing to the KB" [ -z "$(find "$kb_dir" -name '*.md' 2>/dev/null)" ]
  run judge --unjudged
  check "judge --unjudged skips a judged proposal" contains "$OUT" "nothing to judge"
  run judge zzzz0000-1
  expect "judge on an unknown id exits 1" 1
  RC=0
  OUT=$(KB_LEARN_CHILD=1 KB_LEARN_PYTHON="$PY" "$KB_LEARN" judge aaaa1111-1 2>"$WORK/err") || RC=$?
  ERR=$(cat "$WORK/err")
  expect "judge inside a reviewer child exits 2" 2
  printf '#!/bin/sh\ncat > /dev/null\necho not json\n' > "$bindir/claude"
  run judge aaaa1111-1
  expect "a judge answer that is not the schema is a failure, not an error" 0
  check "the failure is printed as unjudged" contains "$OUT" "aaaa1111-1  unjudged"
  check "the failed attempt kept the staged file" [ "$(cksum < "$STATE/proposals/aaaa1111-0000/1.json")" = "$staged_sum" ]
  rm -f "$STATE/judgments.json"

  printf '#!/bin/sh\ncat > /dev/null\ncat "%s"\n' "$WORK/envelope.json" > "$bindir/claude"
  run review list
  expect "review list exits 0" 0
  check "review list shows the id" contains "$OUT" "aaaa1111-1"
  run review show aaaa1111-1
  expect "review show exits 0" 0
  check "review show prints the evidence with the turn" contains "$OUT" "turn 1 (idx 0): tell me about the quokka sanctuary"
  run review show zzzz0000-1
  expect "review show on an unknown id exits 1" 1
  run review accept aaaa1111-1 --store public
  expect "public accept without a terminal exits 2" 2
  check "public accept says a human must run it" contains "$ERR" "human"
  check "public accept wrote nothing" [ ! -e "$kb_dir/entries/rules/quokka-sanctuary-answers.md" ]
  run review accept aaaa1111-1
  expect "private accept exits 0" 0
  check "private accept writes the entry" [ -f "$kb_dir/private/rules/quokka-sanctuary-answers.md" ]
  check "private accept says nothing was committed" contains "$OUT" "not committed"
  check "decisions.json mode 600" [ "$(mode_of "$STATE/decisions.json")" = 600 ]
  check "accepted proposal left staging" [ ! -e "$STATE/proposals/aaaa1111-0000/1.json" ]
  run review accept aaaa1111-1
  expect "a second accept exits 1" 1
  run status
  check "status counts the accepted proposal" contains "$OUT" "proposals_accepted: 1"
  run propose aaaa1111 --force
  expect "propose --force restages" 0
  run review reject aaaa1111-1 --reason "already kept"
  expect "review reject exits 0" 0
  check "rejected.json mode 600" [ "$(mode_of "$STATE/rejected.json")" = 600 ]
  run status
  check "status counts the rejected proposal" contains "$OUT" "proposals_rejected: 1"
  run propose aaaa1111 --force --json
  expect "propose after a reject exits 0" 0
  check "propose drops the rejected proposal" contains "$OUT" '"rejected_before": 1'
  run review list
  check "nothing is pending after the reject" contains "$OUT" "no proposals"
  run review rejected
  expect "review rejected exits 0" 0
  check "review rejected lists the id" contains "$OUT" "aaaa1111-1"
  run review forget aaaa1111-1
  expect "review forget exits 0" 0
  run review rejected
  check "review rejected is empty after forget" contains "$OUT" "no rejected proposals"

  run run --dry-run
  expect "run --dry-run exits 0" 0
  check "run --dry-run lists the candidate count" contains "$OUT" "candidates: "
  check "run --dry-run writes no run state" [ ! -e "$STATE/run-state.json" ]
  run run --if-due
  expect "run --if-due exits 0" 0
  check "run --if-due with nothing to propose prints nothing" [ -z "$OUT" ]
  check "run-state.json mode 600" [ "$(mode_of "$STATE/run-state.json")" = 600 ]
  check "run.lock mode 600" [ "$(mode_of "$STATE/.run.lock")" = 600 ]
  check "run.log mode 600" [ "$(mode_of "$STATE/run.log")" = 600 ]
  check "run.log has the start event" contains "$(cat "$STATE/run.log")" " run-start "
  run run --if-due
  expect "a second run --if-due is silent and exits 0" 0
  check "a second run --if-due prints nothing" [ -z "$OUT" ]
  RC=0
  OUT=$(KB_LEARN_CHILD=1 KB_LEARN_PYTHON="$PY" "$KB_LEARN" run 2>"$WORK/err") || RC=$?
  ERR=$(cat "$WORK/err")
  expect "run inside a reviewer child exits 2" 2
  check "the refusal names the child guard" contains "$ERR" "reviewer child"
  run propose aaaa1111 --force
  run status --line
  expect "status --line exits 0" 0
  check "status --line prints the waiting count first" [ "$(printf '%s\n' "$OUT" | head -n 1)" = "kb-learn: 1 proposals waiting (kb-learn review list)" ]
  check "status --line then says the token has no expiry record" contains "$OUT" "(kb-learn token adopt)"
  run token adopt
  expect "token adopt exits 0" 0
  check "the token meta has mode 600" [ "$(mode_of "$evals_dir/claude-token.meta.json")" = 600 ]
  run token adopt
  expect "token adopt refuses an existing record" 2
  run status --line
  check "status --line is one line once the token has a record" [ "$OUT" = "kb-learn: 1 proposals waiting (kb-learn review list)" ]
  run status
  check "status shows the last run" contains "$OUT" "last_run: "
  check "status shows the auth marker" contains "$OUT" "auth_failed: no"
  check "status shows the token state" contains "$OUT" "token: ok"
  local new_token="e2e-token-0123456789-abcdefghij"
  RC=0
  OUT=$(printf '%s\n' "$new_token" | KB_LEARN_PYTHON="$PY" "$KB_LEARN" token set 2>"$WORK/err") || RC=$?
  ERR=$(cat "$WORK/err")
  expect "token set exits 0" 0
  check "token set never prints the token" lacks "$OUT$ERR" "$new_token"
  check "token set writes the token file" [ "$(cat "$evals_dir/claude-token")" = "$new_token" ]
  check "token file has mode 600" [ "$(mode_of "$evals_dir/claude-token")" = 600 ]
  RC=0
  OUT=$(printf 'too short\n' | KB_LEARN_PYTHON="$PY" "$KB_LEARN" token set 2>"$WORK/err") || RC=$?
  expect "token set refuses a bad shape" 2
  check "a refused token leaves the file alone" [ "$(cat "$evals_dir/claude-token")" = "$new_token" ]
  run token status --json
  check "token status --json says ok" contains "$OUT" '"state": "ok"'
  printf '#!/bin/sh\necho "$@" >> "%s"\n' "$WORK/notified" > "$bindir/osascript"
  cp "$bindir/osascript" "$bindir/notify-send"
  chmod 755 "$bindir/osascript" "$bindir/notify-send"
  run schedule install --dry-run
  expect "schedule install --dry-run exits 0" 0
  check "schedule install --dry-run writes no job file" [ ! -e "$HOME_DIR/Library/LaunchAgents" ] && [ ! -e "$HOME_DIR/.config/systemd" ]
  run schedule status
  expect "schedule status exits 0" 0
  check "schedule status shows the run state" contains "$OUT" "next_due:"
  run notify test
  expect "notify test exits 0" 0
  check "notify test names every channel" contains "$OUT" "ha: skipped"
  check "notify test sent the fixed text on a desktop channel" grep -q "kb-learn: notification test" "$WORK/notified"
  rm -f "$bindir/osascript" "$bindir/notify-send"
  export PATH="$saved_path"
  unset AGENT_EVALS_CONFIG_DIR KB_ROOT

  local config="$HOME_DIR/.config/mnemosyne/learn.json"
  mkdir -p "$(dirname "$config")"
  local bad_config
  for bad_config in '{"bogus": 1}' '{not json' '{"harness":"claude","harness":"claude"}' '{"harness":"nosuch"}' '{"transcripts_root": NaN}' '{"min_human_turns": 0}' '{"model": "--tools"}' '{"budget": 1}' '{"judge_bogus": 1}' '{"judge_model": "sonnet"}' '{"model": "opus"}' '{"model": "claude-opus-4-5"}' '{"judge_max_attempts": 0}' '{"run_max_usd": 0.1}' '{"run_interval_hours": 0}'; do
    printf '%s' "$bad_config" > "$config"
    run status
    expect "bad config exits 2: $bad_config" 2
  done
  printf '%s' '{"harness":"claude","transcripts_root":"~/.claude/projects"}' > "$config"
  run status
  expect "valid config accepted" 0
  rm "$config"
  rmdir "$(dirname "$config")"

  local legacy_config="$HOME_DIR/.config/agent-home/learn.json" # legacy agent-home
  mkdir -p "$(dirname "$legacy_config")" # legacy agent-home
  printf '%s' '{"bogus": 1}' > "$legacy_config"
  run status
  expect "legacy config dir still read" 2
  rm "$legacy_config"
  rmdir "$(dirname "$legacy_config")" # legacy agent-home
  mkdir -p "$(dirname "$config")"

  repo_before=$(git -C "$REPO" status --porcelain -- kb/learn 2>/dev/null || true)
  local inside="$REPO/kb/learn/test-state-should-not-exist"
  RC=0
  OUT=$(KB_LEARN_STATE="$inside" KB_LEARN_PYTHON="$PY" "$KB_LEARN" index 2>"$WORK/err") || RC=$?
  ERR=$(cat "$WORK/err")
  expect "state dir inside the repo exits 2" 2
  check "refusal names the repo" contains "$ERR" "inside the mnemosyne repo"
  repo_after=$(git -C "$REPO" status --porcelain -- kb/learn 2>/dev/null || true)
  check "nothing created in the repo" [ ! -e "$inside" ]
  check "git status unchanged" [ "$repo_before" = "$repo_after" ]
}

run_suite python3
if [[ -x /usr/bin/python3 && "$(command -v python3)" != /usr/bin/python3 ]]; then
  run_suite /usr/bin/python3
fi

echo
echo "$PASS/$((PASS + FAIL)) passed"
[[ "$FAIL" -eq 0 ]]
