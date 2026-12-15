#!/usr/bin/env bash
#
# agent-home installer. Usage: install.sh [--dry-run]
#
# Links the harness configs (Claude Code, opencode) and the KB to this repo, for
# the harnesses that are present. Idempotent. Never deletes or overwrites what it
# did not create: a conflicting file or foreign symlink is skipped with a warning.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd -P)

DRY_RUN_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN_ARGS=(--dry-run) ;;
    -h|--help) echo "usage: install.sh [--dry-run]"; exit 0 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

home_agents=$(cd "$HOME/.agents" 2>/dev/null && pwd -P || true)
if [[ "$ROOT" != "$home_agents" ]]; then
  printf '  [ WARN ] %s is not %s/.agents: hooks expect the KB at ~/.agents/kb\n' "$ROOT" "$HOME" >&2
fi

"$ROOT/adapters/claude/install.sh" ${DRY_RUN_ARGS[@]+"${DRY_RUN_ARGS[@]}"}
"$ROOT/adapters/opencode/install.sh" ${DRY_RUN_ARGS[@]+"${DRY_RUN_ARGS[@]}"}
"$ROOT/kb/install.sh" ${DRY_RUN_ARGS[@]+"${DRY_RUN_ARGS[@]}"}

public_repos="$HOME/.config/agent-home/public-repos"
if [[ -f "$public_repos" ]]; then
  if ! "$ROOT/kb/leakcheck/leakcheck-install" install ${DRY_RUN_ARGS[@]+"${DRY_RUN_ARGS[@]}"}; then
    printf '  [ WARN ] leak-check hook not installed in every listed repo (see above)\n' >&2
  fi
else
  printf '  leak-check pre-push hook: list repos in %s to install it (see kb/leakcheck/README.md)\n' "$public_repos"
fi

echo ''
echo 'agent-home installed'
