#!/usr/bin/env bash
#
# mnemosyne installer. Usage: install.sh [--dry-run] [--adopt]
#
# Links the harness configs (Claude Code, opencode) and the KB to this repo, for
# the harnesses that are present. Idempotent. Never deletes or overwrites what it
# did not create: a conflicting file or foreign symlink is skipped with a warning.
#
# One clone owns the alias file, the stable path symlink, the unattended reviewer job files, the ~/.claude links and the hooks plugin. When another
# clone already does, this run leaves all of them alone and says how to switch. --adopt moves them to this clone
# and moves the previous root's private store (kb/private) here, last, after the child installers succeed. Close every
# running agent session before --adopt (a session started from the previous root keeps it as its root).

set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd -P)
if [[ "$ROOT" == *[[:cntrl:]]* ]]; then
  echo "install.sh: the clone path contains a control character (a newline, for one): move the clone to a plain path" >&2
  exit 2
fi

unset MNEMOSYNE_PRIVATE_FROM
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

ALIAS_FILE="$HOME/.config/mnemosyne/root"
# The stable path for agents to type: a symlink to the clone root. The alias file is for tools that read text.
HOME_LINK="$HOME/.config/mnemosyne/home"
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

# The root that owns the install now, read before this run changes anything: the alias file; else the root that our links in
# ~/.claude point into; else a clone left at the previous default location (a machine that predates the sibling
# layout). Empty on a fresh machine.
PREV_ROOT=""
PREV_SOURCE=""
DEAD_ALIAS_ROOT=""
DEAD_ALIAS_FILE=""
detect_prev_root () {
  local alias_path="$ALIAS_FILE" pair
  PREV_ROOT=""
  PREV_SOURCE=""
  if [[ -f "$alias_path" ]]; then
    PREV_ROOT=$(head -n 1 "$alias_path" 2>/dev/null || true)
    if [[ -n "$PREV_ROOT" && ! -f "$PREV_ROOT/kb/search-kb.sh" ]]; then
      DEAD_ALIAS_ROOT="$PREV_ROOT"
      DEAD_ALIAS_FILE="$alias_path"
      PREV_ROOT=""
    fi
    [[ -z "$PREV_ROOT" ]] || PREV_SOURCE="the alias file $alias_path"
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
  return 0
}

detect_prev_root
# An alias file that names a removed clone, with no other owner found: only --adopt takes the machine over. It exits 0 like the other-root path, so a caller running under `set -e` (the dotfiles install) carries on.
if [[ -n "$DEAD_ALIAS_ROOT" ]]; then
  if [[ -n "$PREV_ROOT" ]]; then
    printf '  [ .. ] the alias file names %s, which is not a clone any more: ignored\n' "$DEAD_ALIAS_ROOT"
  elif [[ "$ADOPT" != 1 ]]; then
    printf '  [ WARN ] the alias file %s names %s, which is not a clone any more: this clone, %s, changes nothing. To take over the install here: %s/install.sh --adopt\n' \
      "$DEAD_ALIAS_FILE" "$DEAD_ALIAS_ROOT" "$ROOT" "$ROOT" >&2
    exit 0
  else
    printf '  [ .. ] the alias file names %s, which is not a clone any more: adopting the install from %s (the private store of %s is not moved)\n' \
      "$DEAD_ALIAS_ROOT" "$ROOT" "$DEAD_ALIAS_ROOT"
  fi
fi

CONFIG_DIR="$HOME/.config/mnemosyne"

# The root that owns the links for the rest of this run.
OWNER_ROOT="$ROOT"
if [[ -n "$PREV_ROOT" && "$PREV_ROOT" != "$ROOT" && "$ADOPT" != 1 ]]; then
  OWNER_ROOT="$PREV_ROOT"
  printf '  [ WARN ] mnemosyne is already installed from %s (%s): this clone, %s, leaves the alias file, the links and the hooks plugin alone. To move them here: %s/install.sh --adopt\n' "$PREV_ROOT" "$PREV_SOURCE" "$ROOT" "$ROOT" >&2
elif [[ -n "$PREV_ROOT" && "$PREV_ROOT" != "$ROOT" ]]; then
  printf '  [ .. ] installed from %s, adopting it from %s\n' "$ROOT" "$PREV_ROOT"
  printf '  [ .. ] close every running agent session before --adopt: a session started from %s keeps that clone as its root\n' "$PREV_ROOT"
else
  printf '  [ .. ] installed from %s\n' "$ROOT"
fi
export MNEMOSYNE_OWNER_ROOT="$OWNER_ROOT"
export MNEMOSYNE_ADOPT="$ADOPT"

# --adopt from a previous root also moves that root's private store (a git clone at kb/private) to this clone, so the
# private notes follow the install. The move runs last, after the child installers succeed: when one of them fails the
# old store stays where it is and the old root still owns the install, so a rerun works. The plan comes first: it
# checks the old and the new location and exports MNEMOSYNE_PRIVATE_FROM, which makes kb/install.sh skip its own
# clone of the private store while the move is planned. After the move, the old root's kb/private is a symlink to the
# new store, so a session that still has the old root writes into the live store and never into a plain directory.
# Nothing else of the previous root is touched, and the root itself is never deleted.
# Test hooks: MNEMOSYNE_MIGRATE_FORCE_COPY=1 takes the copy path even on one filesystem;
# MNEMOSYNE_MIGRATE_FAIL_AFTER_COPY=1 fails after the copy, before the old store is removed.
device_of () { stat -c %d "$1" 2>/dev/null || stat -f %d "$1"; }

MIGRATE_OLD=""
MIGRATE_NEW=""
MIGRATED=0
STAGED=""
COPY_PID=""

# A killed copy leaves kb/private.adopt.* (a part of the private store) in this clone: remove those, by exact name.
remove_stale_staging () {
  local dir
  for dir in "$ROOT"/kb/private.adopt.*; do
    [[ -d "$dir" && ! -L "$dir" ]] || continue
    if [[ ${#DRY_RUN_ARGS[@]} -gt 0 ]]; then
      printf '  [ .. ] would remove %s, left by an interrupted --adopt\n' "$dir"
      continue
    fi
    rm -rf "$dir"
    printf '  [ .. ] removed %s, left by an interrupted --adopt\n' "$dir"
  done
}

plan_private_migration () {
  [[ "$ADOPT" == 1 && -n "$PREV_ROOT" && "$PREV_ROOT" != "$ROOT" ]] || return 0
  local old="$PREV_ROOT/kb/private" new="$ROOT/kb/private"
  remove_stale_staging
  if [[ -L "$old" && "$old" -ef "$new" ]]; then
    printf '  [ OK ] %s already links to the private store at %s\n' "$old" "$new"
    return 0
  fi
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
  MIGRATE_OLD="$old"
  MIGRATE_NEW="$new"
  export MNEMOSYNE_PRIVATE_FROM="$old"
  if [[ ${#DRY_RUN_ARGS[@]} -gt 0 ]]; then
    printf '  [ .. ] would move the private store %s to %s\n' "$old" "$new"
  fi
}

cleanup_copy () {
  [[ -z "$COPY_PID" ]] || kill "$COPY_PID" 2>/dev/null || true
  COPY_PID=""
  [[ -z "$STAGED" ]] || rm -rf "$STAGED"
  STAGED=""
}

migrate_private_store () {
  [[ -n "$MIGRATE_OLD" && ${#DRY_RUN_ARGS[@]} -eq 0 ]] || return 0
  local old="$MIGRATE_OLD" new="$MIGRATE_NEW"
  if [[ -e "$new" || -L "$new" ]]; then
    printf '  [ WARN ] %s appeared during the install: the private store at %s was not moved\n' "$new" "$old" >&2
    return 0
  fi
  if [[ -z "${MNEMOSYNE_MIGRATE_FORCE_COPY:-}" && "$(device_of "$old")" == "$(device_of "$ROOT/kb")" ]]; then
    if ! mv "$old" "$new"; then
      printf '  [ FAIL ] could not move %s to %s; the private store is still at %s\n' "$old" "$new" "$old" >&2
      exit 1
    fi
  else
    STAGED=$(mktemp -d "$ROOT/kb/private.adopt.XXXXXX")
    # An interrupted copy must not leave part of the private store inside this public clone.
    trap 'cleanup_copy; exit 130' INT
    trap 'cleanup_copy; exit 143' TERM
    trap 'cleanup_copy; exit 129' HUP
    trap cleanup_copy EXIT
    cp -Rp "$old/." "$STAGED/" &
    COPY_PID=$!
    if wait "$COPY_PID" \
      && COPY_PID="" \
      && [[ -z "${MNEMOSYNE_MIGRATE_FAIL_AFTER_COPY:-}" ]] \
      && diff -r "$old" "$STAGED" >/dev/null \
      && [[ "$(git -C "$old" status --porcelain 2>&1)" == "$(git -C "$STAGED" status --porcelain 2>&1)" ]] \
      && mv "$STAGED" "$new"; then
      STAGED=""
      rm -rf "$old"
    else
      cleanup_copy
      printf '  [ FAIL ] could not copy %s to %s; the private store is still at %s\n' "$old" "$new" "$old" >&2
      exit 1
    fi
    trap - INT TERM HUP EXIT
  fi
  MIGRATED=1
  printf '  [ OK ] moved the private store %s to %s\n' "$old" "$new"
  if ln -s "$new" "$old"; then
    printf '  [ .. ] left a symlink %s -> %s: a session that still has the previous clone as its root writes into the live store\n' "$old" "$new"
  else
    printf '  [ WARN ] could not link %s to %s: close every session that uses the previous clone\n' "$old" "$new" >&2
  fi
}
plan_private_migration

print_left_behind () {
  [[ "$ADOPT" == 1 && -n "$PREV_ROOT" && "$PREV_ROOT" != "$ROOT" && -d "$PREV_ROOT" ]] || return 0
  if [[ ${#DRY_RUN_ARGS[@]} -gt 0 ]]; then
    printf '  [ .. ] would leave the previous clone %s in place: nothing in it is deleted\n' "$PREV_ROOT"
    return 0
  fi
  printf '  [ .. ] left behind: the previous clone %s is unused now and still on disk. Delete it once no agent session uses it and you have checked that it holds nothing you need.' "$PREV_ROOT"
  if [[ "$MIGRATED" == 1 ]]; then
    printf ' Its kb/private is a symlink to the live store, so deleting the clone removes only the link.'
  fi
  printf '\n'
}

# The per-machine setup that no installer can do. Existence checks only: the files hold secrets or private names.
print_missing_setup () {
  [[ "$OWNER_ROOT" == "$ROOT" ]] || return 0
  local config="$CONFIG_DIR" missing=() note="" item token_set=""
  # The scheduled job and the poke never see AGENT_EVALS_CONFIG_DIR, but a manual `token set` writes there.
  local token="$HOME/.config/agent-evals/claude-token"
  [[ -z "${AGENT_EVALS_CONFIG_DIR:-}" ]] || token_set="env -u AGENT_EVALS_CONFIG_DIR "
  # A dry run of --adopt has not moved the store yet, so a planned move counts as present.
  # The same holds for the clone kb/install.sh plans from a non-empty private-url.
  local planned="$MIGRATE_OLD"
  if [[ ${#DRY_RUN_ARGS[@]} -gt 0 && -n "$(head -n 1 "$config/private-url" 2>/dev/null)" ]]; then
    planned=1
  fi
  if [[ ! -e "$ROOT/kb/private" && -z "$planned" ]]; then
    [[ -f "$config/private-url" ]] || note=" ($config/private-url is missing too)"
    missing+=("private KB store: $ROOT/kb/private is absent$note; see docs/runbooks.md \"Set up the private KB store\"")
  fi
  if [[ ! -f "$config/public-repos" ]]; then
    missing+=("leak check: $config/public-repos is missing; see docs/runbooks.md \"Add a public repo to the leak guard\"")
  elif [[ ! -f "$config/leak-check.json" ]]; then
    missing+=("leak check judge: $config/leak-check.json is missing; see docs/runbooks.md \"Add a public repo to the leak guard\"")
  fi
  if [[ ! -f "$token" ]]; then
    missing+=("reviewer token: $token is missing, so the scheduled job does nothing; run claude setup-token, then $token_set$ROOT/kb/kb-learn token set (docs/runbooks.md \"Rotate the reviewer token\")")
  fi
  # The same test as kb/search-kb.sh.
  local semantic_python="${KB_SEMANTIC_PYTHON:-${KB_SEMANTIC_HOME:-$HOME/.local/share/agent-kb}/venv/bin/python}"
  if [[ ! -f "$semantic_python" || ! -x "$semantic_python" ]]; then
    missing+=("semantic search: not set up; run $ROOT/kb/setup-semantic.sh (docs/runbooks.md \"Set up semantic search\")")
  fi
  [[ ${#missing[@]} -gt 0 ]] || return 0
  printf '  [ .. ] optional setup not done on this machine:\n'
  for item in "${missing[@]}"; do
    printf '  [ .. ]   %s\n' "$item"
  done
}

"$ROOT/adapters/claude/install.sh" ${DRY_RUN_ARGS[@]+"${DRY_RUN_ARGS[@]}"}
"$ROOT/adapters/opencode/install.sh" ${DRY_RUN_ARGS[@]+"${DRY_RUN_ARGS[@]}"}
"$ROOT/kb/install.sh" ${DRY_RUN_ARGS[@]+"${DRY_RUN_ARGS[@]}"}

public_repos="$CONFIG_DIR/public-repos"
if [[ -f "$public_repos" ]]; then
  if ! "$ROOT/kb/leakcheck/leakcheck-install" install ${DRY_RUN_ARGS[@]+"${DRY_RUN_ARGS[@]}"}; then
    printf '  [ WARN ] leak-check hook not installed in every listed repo (see above)\n' >&2
  fi
else
  printf '  leak-check pre-push hook: list repos in %s to install it (see kb/leakcheck/README.md)\n' "$public_repos"
fi

# The private store moves after every installer above succeeded and before the alias file changes hands, so a failed
# move leaves the old root as the owner and a rerun of --adopt moves it.
migrate_private_store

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

# The unattended reviewer job (a launchd agent on macOS, a systemd user timer on Linux) runs kb/kb-learn through the
# stable symlink above, so only the owning clone writes it, after the link. The token file is the per-machine switch:
# without it the job exits at once. --adopt runs this too, so a machine that never had the job files gets them; current
# files stay unchanged, because they never name a clone path. A failure is a warning: the install is complete without
# the job.
if [[ "$OWNER_ROOT" != "$ROOT" ]]; then
  :
elif ! "$ROOT/kb/kb-learn" schedule install ${DRY_RUN_ARGS[@]+"${DRY_RUN_ARGS[@]}"}; then
  printf '  [ WARN ] the unattended reviewer job was not installed (see above); retry with %s/kb/kb-learn schedule install\n' "$ROOT" >&2
fi

print_left_behind
print_missing_setup

echo ''
echo 'mnemosyne installed'
