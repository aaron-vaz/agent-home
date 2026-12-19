#!/bin/bash
# SessionStart: print the one-line Mnemosyne health notice (cache only), then refresh the snapshot when it is
# stale, without waiting for it. A separate script, so the early exits of kb-session-context.sh cannot skip it.
# Never blocks startup: ALWAYS exits 0, and every failure just drops output.
set +e

# A hook that fires inside the reviewer child must not start a snapshot (set but empty counts as set).
[[ -z "${KB_LEARN_CHILD+x}" ]] || exit 0

# Root: MNEMOSYNE_HOME when it names a clone, else the clone this script lives in.
MNEMOSYNE_ROOT="${MNEMOSYNE_HOME:-}"
[[ -f "$MNEMOSYNE_ROOT/kb/mnemosyne" ]] || MNEMOSYNE_ROOT="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
MNEMOSYNE_CLI="$MNEMOSYNE_ROOT/kb/mnemosyne"
[[ -f "$MNEMOSYNE_CLI" && -x "$MNEMOSYNE_CLI" ]] || exit 0

# Drain stdin, so the writer never sees a closed pipe.
[[ -t 0 ]] || cat >/dev/null 2>&1

# timeout(1) is not part of macOS: wait up to 1 s (10 polls) for the status line, then give up on it.
# The output goes through a file, so a stuck status can never hold this hook's stdout.
notice_file="$(mktemp 2>/dev/null)"
if [[ -n "$notice_file" ]]; then
  "$MNEMOSYNE_CLI" status --line </dev/null >"$notice_file" 2>/dev/null &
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
  # One short line, no control characters.
  head -n 1 "$notice_file" 2>/dev/null | LC_ALL=C tr -d '\000-\011\013-\037\177' | cut -c1-200
  rm -f "$notice_file"
fi

# Detached: its own stdio, its own session when a tool can make one, SIGHUP ignored (an ignore survives exec),
# not waited for. The snapshot decides for itself whether it is stale.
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
  exec "${new_session[@]}" "$MNEMOSYNE_CLI" snapshot --if-stale </dev/null >/dev/null 2>&1
) >/dev/null 2>&1 &
disown 2>/dev/null
exit 0
