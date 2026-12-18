#!/bin/bash
# Logs all tool calls to ~/.claude/tool-audit.log for periodic permission auditing.
# Runs as an async PostToolUse hook on every tool.
# Mode 600, rotated at 10 MiB: lib/private-log.sh. Env: TOOL_AUDIT_LOG, CLAUDE_LOG_MAX_BYTES.
set +e

# Tool metadata arrives as JSON on stdin. CLAUDE_TOOL_NAME / CLAUDE_TOOL_INPUT
# are a stale contract and are never set (verified 2026-08-22) — reading them
# made this hook a silent no-op. See validate-git-usage.sh for the full note.
command -v jq &>/dev/null || exit 0

# shellcheck source=lib/private-log.sh
source "$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/private-log.sh" 2>/dev/null || exit 0

PAYLOAD="$(cat 2>/dev/null)"
TOOL_NAME="$(echo "$PAYLOAD" | jq -r '.tool_name // empty' 2>/dev/null)"
[[ -z "$TOOL_NAME" ]] && exit 0

AUDIT_LOG="${TOOL_AUDIT_LOG:-$HOME/.claude/tool-audit.log}"

if [[ "$TOOL_NAME" == "Bash" ]]; then
    CMD="$(echo "$PAYLOAD" | jq -r '.tool_input.command // empty' 2>/dev/null)"
    [[ -z "$CMD" ]] && exit 0
    private_log_append "$AUDIT_LOG" "$(printf '%s\tBash\t%s' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$CMD")"
else
    private_log_append "$AUDIT_LOG" "$(printf '%s\tTool\t%s' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$TOOL_NAME")"
fi

exit 0
