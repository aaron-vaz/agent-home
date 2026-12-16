#!/usr/bin/env bash
#
# agent-home installer. Usage: install.sh [--dry-run] [--adopt]
#
# Links the harness configs (Claude Code, opencode) and the KB to this repo, for
# the harnesses that are present. Idempotent. Never deletes or overwrites what it
# did not create: a conflicting file or foreign symlink is skipped with a warning.
#
# One clone owns the alias file, the stable path symlink, the ~/.claude links and the hooks plugin. When another
# clone already does, this run leaves all of them alone and says how to switch. --adopt moves them to this clone
# and moves the previous root's private store (kb/private) here.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd -P)
if [[ "$ROOT" == *[[:cntrl:]]* ]]; then
  echo "install.sh: the clone path contains a control character (a newline, for one): move the clone to a plain path" >&2
  exit 2
fi

unset AGENT_HOME_PRIVATE_FROM
DRY_RUN_ARGS=()
ADOPT=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN_ARGS=(--dry-run) ;;
    --adopt) ADOPT=1 ;;
    -h|--help) echo "usage: install.sh [--dry-run] [--adopt]"; exit 0 ;;
    *) echo "unknown argument: $arg" >&2; exit 2 ;;
  esac
done

ALIAS_FILE="$HOME/.config/agent-home/root"
# The stable path for agents to type: a symlink to the clone root. The alias file is for tools that read text.
HOME_LINK="$HOME/.config/agent-home/home"
CLAUDE_HOME="$HOME/.claude"

# The root that holds a link of ours: $1 is the link, $2 its path below the root. Empty unless the target is a clone.
link_root () {
  local target
  target=$(readlink "$1" 2>/dev/null) || return 0
  [[ "$target" == */"$2" ]] || return 0
  target="${target%/"$2"}"
  [[ -f "$target/kb/search-kb.sh" ]] && printf '%s' "$target"
  return 0
}

physical () { # a directory path, or the path as given when it is not one
  (cd "$1" 2>/dev/null && pwd -P) || printf '%s' "$1"
}

# The root that owns the install now, read before this run changes anything: the alias file; else the
# root that our links in ~/.claude point into; else a clone left at the previous default location (a machine
# that predates the sibling layout). Empty on a fresh machine.
PREV_ROOT=""
PREV_SOURCE=""
if [[ -f "$ALIAS_FILE" ]]; then
  PREV_ROOT=$(head -n 1 "$ALIAS_FILE" 2>/dev/null || true)
  [[ -z "$PREV_ROOT" ]] || PREV_SOURCE="the alias file $ALIAS_FILE"
fi
if [[ -z "$PREV_ROOT" ]]; then
  for pair in adapters/claude/CLAUDE.md:CLAUDE.md global/persona.md:persona.md kb:kb adapters/claude/hooks:hooks \
    adapters/claude/agents:agents adapters/claude/rules:rules adapters/claude/references:references \
    adapters/claude/scripts:scripts adapters/claude/startup:startup adapters/claude/tests:tests adapters/claude/workflows:workflows; do
    PREV_ROOT=$(link_root "$CLAUDE_HOME/${pair#*:}" "${pair%%:*}")
    if [[ -n "$PREV_ROOT" ]]; then
      PREV_SOURCE="the links in $CLAUDE_HOME"
      break
    fi
  done
fi
if [[ -z "$PREV_ROOT" && -f "$HOME/.agents/kb/search-kb.sh" ]]; then  # legacy ~/.agents
  PREV_ROOT="$HOME/.agents"  # legacy ~/.agents
  PREV_SOURCE="the clone at $HOME/.agents"  # legacy ~/.agents
fi
[[ -z "$PREV_ROOT" ]] || PREV_ROOT=$(physical "$PREV_ROOT")

# The root that owns the links for the rest of this run.
OWNER_ROOT="$ROOT"
if [[ -n "$PREV_ROOT" && "$PREV_ROOT" != "$ROOT" && "$ADOPT" != 1 ]]; then
  OWNER_ROOT="$PREV_ROOT"
  printf '  [ WARN ] agent-home is already installed from %s (%s): this clone, %s, leaves the alias file, the links and the hooks plugin alone. To move them here: %s/install.sh --adopt\n' "$PREV_ROOT" "$PREV_SOURCE" "$ROOT" "$ROOT" >&2
elif [[ -n "$PREV_ROOT" && "$PREV_ROOT" != "$ROOT" ]]; then
  printf '  [ .. ] installed from %s, adopting it from %s\n' "$ROOT" "$PREV_ROOT"
else
  printf '  [ .. ] installed from %s\n' "$ROOT"
fi
export AGENT_HOME_OWNER_ROOT="$OWNER_ROOT"
export AGENT_HOME_ADOPT="$ADOPT"

# --adopt from a previous root also moves that root's private store (a git clone at kb/private), so the
# private notes follow the install. This runs before the child installers: kb/install.sh would otherwise clone a
# second, fresh store from private-url into the empty kb/private here. Nothing else of the previous root is
# touched, and the root itself is never deleted.
# Test hooks: AGENT_HOME_MIGRATE_FORCE_COPY=1 takes the copy path even on one filesystem;
# AGENT_HOME_MIGRATE_FAIL_AFTER_COPY=1 fails after the copy, before the old store is removed.
device_of () { stat -c %d "$1" 2>/dev/null || stat -f %d "$1"; }

migrate_private_store () {
  [[ "$ADOPT" == 1 && -n "$PREV_ROOT" && "$PREV_ROOT" != "$ROOT" ]] || return 0
  local old="$PREV_ROOT/kb/private" new="$ROOT/kb/private" staged
  if [[ ! -e "$old/.git" ]]; then
    if [[ -e "$old" || -L "$old" ]]; then
      printf '  [ WARN ] %s is not a git clone: the private store was not moved\n' "$old" >&2
    fi
    return 0
  fi
  if [[ -L "$old" ]]; then
    printf '  [ WARN ] %s is a symlink: the private store was not moved\n' "$old" >&2
    return 0
  fi
  if [[ -e "$new" || -L "$new" ]]; then
    if [[ -e "$new/.git" ]]; then
      printf '  [ WARN ] both roots hold a private store (%s and %s): nothing was moved; keep one and merge by hand\n' "$old" "$new" >&2
    else
      printf '  [ WARN ] %s exists and is not a git clone, so the private store at %s was not moved\n' "$new" "$old" >&2
    fi
    return 0
  fi
  if [[ ${#DRY_RUN_ARGS[@]} -gt 0 ]]; then
    printf '  [ .. ] would move the private store %s to %s\n' "$old" "$new"
    export AGENT_HOME_PRIVATE_FROM="$old"
    return 0
  fi
  if [[ -z "${AGENT_HOME_MIGRATE_FORCE_COPY:-}" && "$(device_of "$old")" == "$(device_of "$ROOT/kb")" ]]; then
    if ! mv "$old" "$new"; then
      printf '  [ FAIL ] could not move %s to %s; the private store is still at %s\n' "$old" "$new" "$old" >&2
      exit 1
    fi
  else
    staged=$(mktemp -d "$ROOT/kb/private.adopt.XXXXXX")
    if cp -Rp "$old/." "$staged/" \
      && [[ -z "${AGENT_HOME_MIGRATE_FAIL_AFTER_COPY:-}" ]] \
      && diff -r "$old" "$staged" >/dev/null \
      && [[ "$(git -C "$old" status --porcelain 2>&1)" == "$(git -C "$staged" status --porcelain 2>&1)" ]] \
      && mv "$staged" "$new"; then
      rm -rf "$old"
    else
      rm -rf "$staged"
      printf '  [ FAIL ] could not copy %s to %s; the private store is still at %s\n' "$old" "$new" "$old" >&2
      exit 1
    fi
  fi
  printf '  [ OK ] moved the private store %s to %s\n' "$old" "$new"
}
migrate_private_store

print_left_behind () {
  [[ "$ADOPT" == 1 && -n "$PREV_ROOT" && "$PREV_ROOT" != "$ROOT" ]] || return 0
  if [[ ${#DRY_RUN_ARGS[@]} -gt 0 ]]; then
    printf '  [ .. ] would leave the previous clone %s in place: nothing in it is deleted\n' "$PREV_ROOT"
    return 0
  fi
  printf '  [ .. ] left behind: the previous clone %s is unused now and still on disk. It is safe to delete after you check it holds nothing you need.\n' "$PREV_ROOT"
}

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

# Written last, so the checks above saw the previous root. Another clone's alias stays unless --adopt.
if [[ "$OWNER_ROOT" != "$ROOT" ]]; then
  :
elif [[ -L "$ALIAS_FILE" ]]; then
  printf '  [ WARN ] %s is a symlink: not rewritten\n' "$ALIAS_FILE" >&2
elif [[ -f "$ALIAS_FILE" && "$(head -n 1 "$ALIAS_FILE")" == "$ROOT" && "$(stat -c %a "$ALIAS_FILE" 2>/dev/null || stat -f %Lp "$ALIAS_FILE")" == 644 ]]; then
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

# The stable symlink follows the alias file's ownership rules: only the owning clone writes it, --adopt moves it,
# the owner's rerun restores it. mv does not follow the destination (-T on GNU, -h on BSD), so replacing a link
# that points at a directory swaps the link and never lands inside the old clone.
if [[ "$OWNER_ROOT" != "$ROOT" ]]; then
  :
elif [[ -e "$HOME_LINK" && ! -L "$HOME_LINK" ]]; then
  printf '  [ WARN ] %s exists and is not a symlink: not rewritten; move it aside and rerun\n' "$HOME_LINK" >&2
elif [[ -L "$HOME_LINK" && "$(readlink "$HOME_LINK")" == "$ROOT" ]]; then
  printf '  [ OK ] %s: ok, points at %s\n' "$HOME_LINK" "$ROOT"
elif [[ ${#DRY_RUN_ARGS[@]} -gt 0 ]]; then
  printf '  [ .. ] would link %s -> %s\n' "$HOME_LINK" "$ROOT"
else
  mkdir -p "$(dirname "$HOME_LINK")"
  link_tmp="$HOME_LINK.tmp.$$"
  rm -f "$link_tmp"
  ln -s "$ROOT" "$link_tmp"
  if mv -fT "$link_tmp" "$HOME_LINK" 2>/dev/null || mv -fh "$link_tmp" "$HOME_LINK" 2>/dev/null; then
    printf '  [ OK ] %s -> %s\n' "$HOME_LINK" "$ROOT"
  else
    rm -f "$link_tmp"
    printf '  [ WARN ] could not replace %s: not rewritten\n' "$HOME_LINK" >&2
  fi
fi

print_left_behind

echo ''
echo 'agent-home installed'
