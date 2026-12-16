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

ALIAS_FILE="$HOME/.config/agent-home/root"
# Read before this run writes it: it decides the warning, and which links this clone may take over.
PREV_ROOT=$(head -n 1 "$ALIAS_FILE" 2>/dev/null || true)

home_agents=$(cd "$HOME/.agents" 2>/dev/null && pwd -P || true)  # the clone location by default
if [[ -z "$PREV_ROOT" || "$ROOT" == "$PREV_ROOT" || "$ROOT" == "$home_agents" ]]; then
  printf '  [ .. ] installed from %s\n' "$ROOT"
else
  printf '  [ WARN ] %s is neither %s/.agents nor the root %s names (%s): links to that root are left alone, and so is %s\n' "$ROOT" "$HOME" "$ALIAS_FILE" "$PREV_ROOT" "$ALIAS_FILE" >&2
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

# Written last, so the checks above saw the previous root. A root that another clone registered stays.
if [[ -n "$PREV_ROOT" && "$PREV_ROOT" != "$ROOT" ]]; then
  :
elif [[ -L "$ALIAS_FILE" ]]; then
  printf '  [ WARN ] %s is a symlink: not rewritten\n' "$ALIAS_FILE" >&2
elif [[ "$PREV_ROOT" == "$ROOT" && "$(stat -c %a "$ALIAS_FILE" 2>/dev/null || stat -f %Lp "$ALIAS_FILE")" == 644 ]]; then
  printf '  [ OK ] %s: ok, names %s\n' "$ALIAS_FILE" "$ROOT"
elif [[ ${#DRY_RUN_ARGS[@]} -gt 0 ]]; then
  printf '  [ .. ] would write %s: %s\n' "$ALIAS_FILE" "$ROOT"
else
  mkdir -p "$(dirname "$ALIAS_FILE")"
  alias_tmp=$(mktemp "$ALIAS_FILE.XXXXXX")
  printf '%s\n' "$ROOT" > "$alias_tmp"
  chmod 644 "$alias_tmp"
  mv "$alias_tmp" "$ALIAS_FILE"
  printf '  [ OK ] %s: %s\n' "$ALIAS_FILE" "$ROOT"
fi

echo ''
echo 'agent-home installed'
