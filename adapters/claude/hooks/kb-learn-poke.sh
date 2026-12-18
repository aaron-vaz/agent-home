#!/bin/bash
# SessionStart: print the kb-learn notices (proposals waiting, token expiry), then poke the unattended
# reviewer (kb-learn run --if-due) without waiting for it. A separate script, so the early exits of
# kb-session-context.sh (no project, no Python) cannot skip the poke.
# Never blocks startup: ALWAYS exits 0, and every failure just drops output.
set +e

# A hook that fires inside the reviewer child must not start a run (set but empty counts as set).
[[ -z "${KB_LEARN_CHILD+x}" ]] || exit 0

# Root: MNEMOSYNE_HOME when it names a clone, else the legacy AGENT_HOME when it names one, else the clone this script lives in. # legacy agent-home
MNEMOSYNE_ROOT="${MNEMOSYNE_HOME:-}"
if [[ ! -f "$MNEMOSYNE_ROOT/kb/search-kb.sh" ]]; then
  MNEMOSYNE_ROOT="${AGENT_HOME:-}" # legacy agent-home
fi
[[ -f "$MNEMOSYNE_ROOT/kb/search-kb.sh" ]] || MNEMOSYNE_ROOT="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
KB_LEARN="$MNEMOSYNE_ROOT/kb/kb-learn"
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

# Detached: its own stdio, its own session when a tool can make one, SIGHUP ignored (an ignore survives exec, and
# run.py keeps it), not waited for. The run decides for itself whether it is due.
# The state and token dirs are the defaults, as in the scheduled job: with KB_LEARN_STATE, XDG_STATE_HOME or
# AGENT_EVALS_CONFIG_DIR set in this session the poke and the job would keep separate run state and review twice.
# perl first: it ships with macOS and Linux, and a bare python3 on a Mac without the developer tools opens an installer.
if command -v perl >/dev/null 2>&1; then
  new_session=(perl -e 'use POSIX (); POSIX::setsid(); exec @ARGV or exit 127' --)
elif command -v python3 >/dev/null 2>&1; then
  new_session=(python3 -c 'import os, sys
try:
    os.setsid()
except OSError:
    pass
os.execv(sys.argv[1], sys.argv[1:])')
else
  new_session=()
fi
(
  trap '' HUP
  exec env -u KB_LEARN_STATE -u XDG_STATE_HOME -u AGENT_EVALS_CONFIG_DIR \
    "${new_session[@]}" "$KB_LEARN" run --if-due </dev/null >/dev/null 2>&1
) >/dev/null 2>&1 &
disown 2>/dev/null
exit 0
