#!/bin/bash
# SessionStart: print the kb-learn notices (proposals waiting, token expiry), then poke the unattended
# reviewer (kb-learn run --if-due) without waiting for it. A separate script, so the early exits of
# kb-session-context.sh (no project, no Python) cannot skip the poke.
# Never blocks startup: ALWAYS exits 0, and every failure just drops output.
set +e

# A hook that fires inside the reviewer child must not start a run (set but empty counts as set).
[[ -z "${KB_LEARN_CHILD+x}" ]] || exit 0

# Root: AGENT_HOME when it names an agent-home clone, else the clone this script lives in.
AGENT_HOME_ROOT="${AGENT_HOME:-}"
[[ -f "$AGENT_HOME_ROOT/kb/search-kb.sh" ]] || AGENT_HOME_ROOT="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
KB_LEARN="$AGENT_HOME_ROOT/kb/kb-learn"
[[ -f "$KB_LEARN" && -x "$KB_LEARN" ]] || exit 0

# Drain stdin, so the writer never sees a closed pipe.
[[ -t 0 ]] || cat >/dev/null 2>&1

# timeout(1) is not part of macOS: wait up to 1 s (10 polls) for the status line, then give up on it.
# The output goes through a file, so a stuck status can never hold this hook's stdout.
notice_file="$(mktemp 2>/dev/null)"
if [[ -n "$notice_file" ]]; then
  "$KB_LEARN" status --line </dev/null >"$notice_file" 2>/dev/null &
  status_pid=$!
  polls=0
  while kill -0 "$status_pid" 2>/dev/null && ((polls < 10)); do
    sleep 0.1
    polls=$((polls + 1))
  done
  if kill -0 "$status_pid" 2>/dev/null; then
    kill -9 "$status_pid" 2>/dev/null
    : >"$notice_file"
  fi
  wait "$status_pid" 2>/dev/null
  # At most two short lines, no control characters (newline stays).
  head -n 2 "$notice_file" 2>/dev/null | LC_ALL=C tr -d '\000-\011\013-\037\177' | cut -c1-200
  rm -f "$notice_file"
fi

# Detached: its own stdio, SIGHUP ignored, not waited for. The run decides for itself whether it is due.
(
  trap '' HUP
  exec "$KB_LEARN" run --if-due </dev/null >/dev/null 2>&1
) >/dev/null 2>&1 &
disown 2>/dev/null
exit 0
