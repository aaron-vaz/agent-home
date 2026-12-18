#!/bin/bash
# PreToolUse(Edit|Write|NotebookEdit): the main session does not edit code —
# implementation goes through the impl-orchestrator subagent.
#
# Main-thread vs subagent: `agent_id` is present in the hook payload only when
# the call comes from inside a subagent (verified 2026-09-30, v2.1.285). So a
# missing agent_id == main thread. Do NOT run the main session with --agent or
# the `agent` setting: that would stamp agent_type on main-thread calls too.
#
# Always allowed from the main thread:
#   - anything under a `.claude/` directory (config, agents, memory)
#   - the mnemosyne clone (knowledge base): MNEMOSYNE_HOME, and the clone this script lives in, also spelled
#     through the stable symlink ~/.config/mnemosyne/home when that points at the same directory (legacy names also read: AGENT_HOME, ~/.config/agent-home/home) # legacy agent-home
#   - temp dirs (scratchpads, throwaway `mcc` sessions)
#   - everything, when CC_MAIN_EDITS=1 (escape hatch: `CC_MAIN_EDITS=1 cc`)
# A target with a `..` segment is judged by its physical spelling only (the kernel follows symlinks before it applies
# `..`, so a root prefix in front of `..` proves nothing); when its directory does not exist, it is denied.
# Bash is deliberately not gated: ad-hoc questions need it, and shell-level
# writes can't be told apart from reads reliably.
set +e
# Roots that may be edited: MNEMOSYNE_HOME and the legacy AGENT_HOME when each names a clone, and the clone this script lives in. # legacy agent-home
# Each is rejected when it is relative, empty, /, HOME or a parent of HOME: a root like that would exempt
# unrelated projects. Each is matched under its literal and its symlink-free spelling (and the stable symlink's).
command -v jq &>/dev/null || exit 0

PAYLOAD="$(cat 2>/dev/null)"
[[ -z "$PAYLOAD" ]] && exit 0

AGENT_ID="$(echo "$PAYLOAD" | jq -r '.agent_id // empty' 2>/dev/null)"
[[ -n "$AGENT_ID" ]] && exit 0
[[ "${CC_MAIN_EDITS:-}" == "1" ]] && exit 0

TARGET="$(echo "$PAYLOAD" | jq -r '.tool_input.file_path // .tool_input.notebook_path // empty' 2>/dev/null)"
[[ -z "$TARGET" ]] && exit 0

# Resolve symlinks in the deepest parent that exists, so ~/.claude/x and the clone path agree even when
# a Write creates new directories.
EXISTING="$(dirname "$TARGET")"
while [[ "$EXISTING" != / && "$EXISTING" != . && ! -d "$EXISTING" ]]; do
  EXISTING="$(dirname "$EXISTING")"
done
RESOLVED_BASE="$(cd "$EXISTING" 2>/dev/null && pwd -P)"
if [[ -n "$RESOLVED_BASE" && "$EXISTING" == . ]]; then
  RESOLVED="${RESOLVED_BASE%/}/${TARGET#./}"
elif [[ -n "$RESOLVED_BASE" ]]; then
  RESOLVED="${RESOLVED_BASE%/}${TARGET#"${EXISTING%/}"}"
else
  RESOLVED="$TARGET"
fi

HOME_LITERAL="${HOME%/}"
HOME_PHYSICAL="$(cd -P "$HOME" 2>/dev/null && pwd)"
ALLOWED_ROOTS=()
add_root () { # candidate root
  local literal="${1%/}" physical
  [[ "$literal" == /* ]] || return 0
  physical="$(cd -P "$literal" 2>/dev/null && pwd)" || return 0
  [[ -n "$physical" && "$physical" != / ]] || return 0
  local home
  for home in "$HOME_LITERAL" "$HOME_PHYSICAL"; do
    [[ -z "$home" ]] && continue
    [[ "$physical" == "$home" || "$literal" == "$home" || "$home/" == "$physical/"* || "$home/" == "$literal/"* ]] && return 0
  done
  ALLOWED_ROOTS+=("$literal" "$physical")
  # The stable path symlink points at the root: an edit spelled through it is an edit under the root.
  [[ "$HOME_LITERAL/.config/mnemosyne/home" -ef "$physical" ]] && ALLOWED_ROOTS+=("$HOME_LITERAL/.config/mnemosyne/home")
  [[ "$HOME_LITERAL/.config/agent-home/home" -ef "$physical" ]] && ALLOWED_ROOTS+=("$HOME_LITERAL/.config/agent-home/home") # legacy agent-home
  return 0
}
[[ -n "${MNEMOSYNE_HOME:-}" && -f "$MNEMOSYNE_HOME/kb/search-kb.sh" ]] && add_root "$MNEMOSYNE_HOME"
[[ -n "${AGENT_HOME:-}" && -f "$AGENT_HOME/kb/search-kb.sh" ]] && add_root "$AGENT_HOME" # legacy agent-home
add_root "$(cd -P "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"

CANDIDATES=("$TARGET" "$RESOLVED")
case "/$TARGET/" in
  */../*)
    CANDIDATES=()
    TARGET_BASE="$(basename "$TARGET")"
    TARGET_DIR="$(cd -P "$(dirname "$TARGET")" 2>/dev/null && pwd)"
    if [[ -n "$TARGET_DIR" && "$TARGET_BASE" != .. && "$TARGET_BASE" != . ]]; then
      CANDIDATES=("${TARGET_DIR%/}/$TARGET_BASE")
    fi
    ;;
esac

for candidate in "${CANDIDATES[@]}"; do
  case "$candidate" in
    */.claude/*|/tmp/*|/private/tmp/*|/var/folders/*|/private/var/folders/*) exit 0 ;;
  esac
  if [[ -n "${TMPDIR:-}" && "$candidate" == "${TMPDIR%/}"/* ]]; then
    exit 0
  fi
  for root in "${ALLOWED_ROOTS[@]}"; do
    [[ "$candidate" == "$root"/* ]] && exit 0
  done
done

REASON="The main session doesn't edit code — delegate. Spawn the impl-orchestrator subagent (Agent tool, subagent_type \"impl-orchestrator\", NO model parameter) with a full brief: goal, constraints, acceptance criteria, relevant paths. For a trivial 1-3 file mechanical edit, spawn quick-editor instead. Do NOT work around this with Bash file writes (sed -i, heredocs, python/tee redirects) — delegate. Blocked target: $TARGET. To edit directly in a session on purpose, relaunch with CC_MAIN_EDITS=1."

jq -n --arg reason "$REASON" '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: $reason}}'
exit 0
