#!/bin/bash
# SessionStart: put the KB context a session needs up front into context.
#   A) brief lines for the current project (shell only, so it survives any
#      Python problem);
#   B) mandatory rules, then project navigation, from separate kb_context.py
#      calls, so slow or failing navigation cannot lose the rules.
# Never blocks startup: ALWAYS exits 0, and every failure just drops output.
#
# Env: KB_ROOT, KB_HOOK_PYTHON, KB_HOOK_TIMEOUT (seconds, per Python call),
# KB_HOOK_DEADLINE (seconds from hook start for all Python calls together),
# KB_CONTEXT_BUDGET / KB_NAV_BUDGET / KB_PRIVATE_DIR (read by kb_context.py).
set +e

# Root: MNEMOSYNE_HOME when it names a clone, else the clone this script lives in.
MNEMOSYNE_ROOT="${MNEMOSYNE_HOME:-}"
[[ -f "$MNEMOSYNE_ROOT/kb/search-kb.sh" ]] || MNEMOSYNE_ROOT="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
KB_ROOT="${KB_ROOT:-$MNEMOSYNE_ROOT/kb}"
# Event recording is best effort: a missing library must not change behaviour.
. "$MNEMOSYNE_ROOT/kb/kb-events.sh" 2>/dev/null || kb_event() { :; }
type kb_now_ms >/dev/null 2>&1 || kb_now_ms() { echo 0; }
START_MS="$(kb_now_ms 2>/dev/null)"
# Inner searches and context builds are the hook's work, not agent usage.
export KB_EVENT_ACTOR=hook
# First line of the context, then the variables for the session's shell commands (SessionStart hooks append export lines to CLAUDE_ENV_FILE).
echo "mnemosyne root: $MNEMOSYNE_ROOT"
if [[ -n "${CLAUDE_ENV_FILE:-}" ]]; then
  # Single quotes, so sh and dash read it back too (printf %q writes $'..' for some names).
  single_quote="'"
  escaped_quote="'\\''"
  printf "export MNEMOSYNE_HOME='%s'\n" "${MNEMOSYNE_ROOT//$single_quote/$escaped_quote}" >> "$CLAUDE_ENV_FILE" 2>/dev/null
fi
PY="${KB_HOOK_PYTHON:-python3}"
LIMIT="${KB_HOOK_TIMEOUT:-5}"
# Under this hook's timeout in plugin/hooks/hooks.json (15): a killed hook prints nothing.
DEADLINE="${KB_HOOK_DEADLINE:-12}"
export PYTHONDONTWRITEBYTECODE=1

# Drain stdin even without jq, so the writer never sees a closed pipe.
INPUT=""
[[ -t 0 ]] || INPUT="$(cat 2>/dev/null)"
CWD=""
SESSION=""
SOURCE=""
if [[ -n "$INPUT" ]] && command -v jq >/dev/null 2>&1; then
  # The cwd comes last behind a marker, so it keeps any newline it has.
  PARSED="$(printf '%s' "$INPUT" | jq -r '((.session_id // "") | tostring | gsub("[\n\t]"; " ")),
                 ((.source // "") | tostring | gsub("[\n\t]"; " ")),
                 ("C" + (.cwd // ""))' 2>/dev/null)"
  if [[ "$PARSED" == *$'\n'*$'\n'C* ]]; then
    SESSION="${PARSED%%$'\n'*}"
    PARSED="${PARSED#*$'\n'}"
    SOURCE="${PARSED%%$'\n'*}"
    CWD="${PARSED#*$'\n'C}"
  fi
fi
[[ -n "$CWD" && -d "$CWD" ]] || CWD="$PWD"

# Same key as the claim directories of kb-feedback-push.sh and kb_reminder.py. Characters outside
# the set are deleted, not replaced, for the exported id, so single quotes cannot occur in it.
SESSION_KEY=""
if [[ -n "$SESSION" ]]; then
  SESSION_KEY="$(printf '%s' "$SESSION" | LC_ALL=C tr -c 'A-Za-z0-9_-' '_')"
  if [[ -n "${CLAUDE_ENV_FILE:-}" ]]; then
    EXPORT_ID="$(printf '%s' "$SESSION" | LC_ALL=C tr -cd 'A-Za-z0-9_-')"
    [[ -z "$EXPORT_ID" ]] || printf "export KB_SESSION_ID='%s'\n" "$EXPORT_ID" >> "$CLAUDE_ENV_FILE" 2>/dev/null
  fi
fi

# Claims made before a compaction describe context that is gone: clear them so the rules are pushed
# again. Independent of KB_EVENTS. Done before any output, so this run's own output is unaffected.
REPUSH_N=-1
if [[ "$SOURCE" == "compact" && -n "$SESSION_KEY" && "$SESSION_KEY" != "." && "$SESSION_KEY" != ".." && "$SESSION_KEY" != */* ]]; then
  REPUSH_N=0
  CLAIM_TMP="${TMPDIR:-/tmp}"
  FEEDBACK_CLAIMS="${CLAIM_TMP%/}/claude-kb-feedback-push/$SESSION_KEY"
  if [[ -n "${KB_REMINDER_STATE_DIR:-}" ]]; then
    ACTION_CLAIMS="$KB_REMINDER_STATE_DIR/$SESSION_KEY"
  else
    while [[ "$CLAIM_TMP" == */ ]]; do CLAIM_TMP="${CLAIM_TMP%/}"; done
    ACTION_CLAIMS="$CLAIM_TMP/claude-kb-action-reminder/$SESSION_KEY"
  fi
  for claims in "$FEEDBACK_CLAIMS" "$ACTION_CLAIMS"; do
    [[ -d "$claims" ]] || continue
    rm -rf -- "$claims" 2>/dev/null
    REPUSH_N=$((REPUSH_N + 1))
  done
fi

SKIPPED=""
PARTIAL=""
TIMED_OUT=""
BRIEF=""
SHOWN_BLOCKS=""

# Records the run from what was already captured. Prints nothing; the hook exits 0 whatever happens.
record_run() {
  local end_ms elapsed status line rest slug base seen="" n=0 acc="" marker
  if ((REPUSH_N >= 0)); then
    kb_event push repush ok 0 "$REPUSH_N" "" compact "$SESSION" main "$PROJECT" claude hook >/dev/null 2>&1
  fi
  end_ms="$(kb_now_ms 2>/dev/null)"
  elapsed=$((end_ms - START_MS)) 2>/dev/null || elapsed=0
  ((elapsed >= 0)) 2>/dev/null || elapsed=0
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    marker="${line:0:1}"
    rest="${line#*| }"
    slug="${rest%% |*}"
    slug="${slug%% *}"
    [[ -n "$slug" && "$line" == *" | "* ]] || continue
    case ",$seen," in *",$slug,"*) continue ;; esac
    seen="$seen,$slug"
    n=$((n + 1))
    [[ "$marker" == "*" ]] && slug="$slug:p"
    acc="${acc:+$acc,}$slug"
  done <<<"$BRIEF"
  while IFS= read -r line; do
    [[ "$line" == "- "* ]] || continue
    base="${line#- }"
    base="${base%% *}"
    base="${base%:}"
    [[ -n "$base" ]] || continue
    case ",$seen," in *",$base,"*) continue ;; esac
    seen="$seen,$base"
    n=$((n + 1))
    acc="${acc:+$acc,}$base"
  done <<<"$SHOWN_BLOCKS"
  if [[ -n "$TIMED_OUT" ]]; then
    status=timeout
  elif [[ -n "$PARTIAL" ]]; then
    status=partial
  elif [[ -n "$SKIPPED" ]]; then
    status=skipped
  elif ((elapsed > 3000)); then
    status=late
  elif ((n == 0)); then
    status=empty
  else
    status=ok
  fi
  kb_event push session "$status" "$elapsed" "$n" "$acc" "${SOURCE:--}" "$SESSION" main "$PROJECT" claude hook >/dev/null 2>&1
}
trap 'record_run >/dev/null 2>&1; exit 0' EXIT

# The common git dir names the main repository from nested dirs and linked
# worktrees alike. An inherited GIT_DIR would override -C.
COMMON="$(unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR
  git -C "$CWD" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"
PROJECT=""
# git older than 2.31 echoes the unknown flag back instead of failing.
if [[ "$COMMON" == /* && "$COMMON" != *$'\n'* ]]; then
  PROJECT="${COMMON##*/}"
  if [[ "$PROJECT" == ".git" ]]; then
    PROJECT="${COMMON%/.git}"
    PROJECT="${PROJECT##*/}"
  else
    PROJECT="${PROJECT%.git}"
  fi
fi
[[ -n "$PROJECT" ]] || PROJECT="$(basename "$CWD")"
[[ -n "$PROJECT" ]] || { SKIPPED=1; exit 0; }

[[ -x "$KB_ROOT/search-kb.sh" ]] || PARTIAL=1
BRIEF="$("$KB_ROOT/search-kb.sh" --project "$PROJECT" --brief 2>/dev/null | head -8)"
if [[ -n "$BRIEF" ]]; then
  echo "## KB entries possibly relevant to repo '$PROJECT' — ask the user which (if any) to load in full via search-kb.sh --full, do not dump all of them:"
  echo "$BRIEF"
fi

# timeout(1) is not part of macOS. The watchdog must not hold the hook's stdout,
# or startup would wait for its sleep.
guarded() {
  local pid watchdog rc limit
  limit=$((DEADLINE - SECONDS))
  ((limit > 0)) || return 124
  ((limit < LIMIT)) || limit="$LIMIT"
  "$@" &
  pid=$!
  (
    trap 'kill "$sleeper" 2>/dev/null; exit 0' TERM
    sleep "$limit" &
    sleeper=$!
    wait "$sleeper" && kill -9 "$pid"
  ) </dev/null >/dev/null 2>&1 &
  watchdog=$!
  wait "$pid"
  rc=$?
  kill "$watchdog" 2>/dev/null
  wait "$watchdog" 2>/dev/null
  return "$rc"
}

[[ -f "$KB_ROOT/kb_context.py" ]] || { SKIPPED=1; exit 0; }
command -v "$PY" >/dev/null 2>&1 || { SKIPPED=1; exit 0; }
guarded "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1
rc=$?
if [[ $rc -ne 0 ]]; then
  [[ $rc -eq 124 || $rc -eq 137 ]] && TIMED_OUT=1
  SKIPPED=1
  exit 0
fi

context() {  # mandatory | nav
  guarded "$PY" -B "$KB_ROOT/kb_context.py" "$1" --kb-root "$KB_ROOT" --project="$PROJECT" 2>/dev/null
}

# Captured first: a run that dies half way must not leave partial context.
# A blank line goes before whatever follows earlier output.
SHOWN="$BRIEF"
for part in mandatory nav; do
  EXTRA="$(context "$part")" 2>/dev/null
  rc=$?
  if [[ $rc -eq 124 || $rc -eq 137 ]]; then
    TIMED_OUT=1
  elif [[ $rc -ne 0 ]]; then
    PARTIAL=1
  fi
  if [[ $rc -eq 0 && -n "$EXTRA" ]]; then
    [[ -n "$SHOWN" ]] && echo ""
    printf '%s\n' "$EXTRA"
    SHOWN_BLOCKS="$SHOWN_BLOCKS"$'\n'"$EXTRA"
    SHOWN=1
  fi
done
exit 0
