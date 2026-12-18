#!/usr/bin/env bash
# Soft nag: if commits happened today but no KB entry was touched today, remind
# before the session wraps up. Never blocks.
set -euo pipefail

# Overridable for tests; default to the real files in normal use.
COMMAND_LOG="${COMMAND_LOG:-$HOME/.claude/command-log.txt}"
# Root: MNEMOSYNE_HOME when it names a clone, else the legacy AGENT_HOME when it names one, else the clone this script lives in. # legacy agent-home
MNEMOSYNE_ROOT="${MNEMOSYNE_HOME:-}"
if [[ ! -f "$MNEMOSYNE_ROOT/kb/search-kb.sh" ]]; then
  MNEMOSYNE_ROOT="${AGENT_HOME:-}" # legacy agent-home
fi
[[ -f "$MNEMOSYNE_ROOT/kb/search-kb.sh" ]] || MNEMOSYNE_ROOT="$(cd -P "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
KB_ENTRIES_DIR="${KB_ENTRIES_DIR:-$MNEMOSYNE_ROOT/kb/entries}"
KB_PRIVATE_DIR="${KB_PRIVATE_DIR:-$MNEMOSYNE_ROOT/kb/private}"

# command-log.txt lines look like: "2026-07-18T14:42:31Z: <command>" (ISO,
# from log-bash-command.sh) — anchor to line start on that format. The log rotates
# at 10 MiB, so a commit just before a rotation sits in "$COMMAND_LOG.1".
TODAY=$(date -u +"%Y-%m-%d")

COMMITTED_TODAY=false
if grep -q "^${TODAY}.*git commit" "$COMMAND_LOG" "$COMMAND_LOG.1" 2>/dev/null; then
  COMMITTED_TODAY=true
fi

[[ "$COMMITTED_TODAY" == "false" ]] && exit 0

# `find -L` is required, not cosmetic: entries/ (or kb/private/) may be a
# symlink on some machines, and plain `find` does not follow a symlinked start
# point — it returned zero matches, so this always warned. Capture the output and test non-empty
# rather than `| grep -q .`, which can SIGPIPE find under pipefail.
FRESH=""
for dir in "$KB_ENTRIES_DIR" "$KB_PRIVATE_DIR"; do
  [[ -d "$dir" ]] || continue
  FRESH+="$(find -L "$dir" -name '*.md' -mtime -1 2>/dev/null || true)"
done

if [[ -z "$FRESH" ]]; then
  echo "⚠️  Commits made today but no KB entry created/updated in the last 24h ($KB_PRIVATE_DIR/ or $KB_ENTRIES_DIR/). If this session had lasting decisions or context, capture them before closing out."
fi
exit 0
