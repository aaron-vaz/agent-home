#!/bin/bash
# Logs each Bash command to ~/.claude/command-log.txt as "<ISO>: <command>".
# Runs as a synchronous PostToolUse/Bash hook: kb-session-reminder.sh, cutover.sh and
# the eval canary read the log and need the line written before the next step.
# Mode 600, rotated at 10 MiB: lib/private-log.sh. Env: COMMAND_LOG, CLAUDE_LOG_MAX_BYTES.
set +e

command -v jq &>/dev/null || exit 0

# shellcheck source=lib/private-log.sh
source "$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/private-log.sh" 2>/dev/null || exit 0

CMD="$(jq -r '.tool_input.command // empty' 2>/dev/null)"
[[ -z "$CMD" ]] && exit 0

private_log_append "${COMMAND_LOG:-$HOME/.claude/command-log.txt}" "$(date -u +%Y-%m-%dT%H:%M:%SZ): $CMD"

exit 0
