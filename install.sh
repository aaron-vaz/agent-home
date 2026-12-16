#!/usr/bin/env bash
#
# agent-home installer. Usage: install.sh [--dry-run] [--adopt]
#
# Links the harness configs (Claude Code, opencode) and the KB to this repo, for
# the harnesses that are present. Idempotent. Never deletes or overwrites what it
# did not create: a conflicting file or foreign symlink is skipped with a warning.
#
# One clone owns the alias file, the ~/.claude links and the hooks plugin. When another clone already
# does, this run leaves all three alone and says how to switch. --adopt moves them to this clone.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd -P)
if [[ "$ROOT" == *[[:cntrl:]]* ]]; then
  echo "install.sh: the clone path contains a control character (a newline, for one): move the clone to a plain path" >&2
  exit 2
fi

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

echo ''
echo 'agent-home installed'
