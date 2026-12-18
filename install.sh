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
LEGACY_CONFIG_DIR="$HOME/.config/agent-home"  # legacy agent-home
LEGACY_STATE_DIR="$HOME/.local/state/agent-home"  # legacy agent-home
LEGACY_ALIAS_FILE="$LEGACY_CONFIG_DIR/root"  # legacy agent-home
LEGACY_PLUGIN_CACHE="${CLAUDE_CONFIG_DIR:-$CLAUDE_HOME}/plugins/cache/agent-home"  # legacy agent-home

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

# The root that owns the install now, read before this run changes anything: the alias file (the legacy one when
# the new one is absent: a machine that has not been migrated, or a dry run); else the root that our links in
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
  [[ -f "$alias_path" ]] || alias_path="$LEGACY_ALIAS_FILE"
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

# Moves a directory of the old name to the new name, in the same parent (rename(2): modes are kept), and leaves a
# relative symlink at the old name for readers that still use it. Nothing is deleted. Old absent, or already a link
# to the new directory: nothing happens and nothing is printed. A new directory that appears while the old one still
# exists is never merged. New present and old absent (a run killed between the mv and the ln) is left as it is: a
# fresh machine looks the same, and a legacy link must never appear there (a rerun after a half-done migration
# does not recreate the old-name link).
migrate_dir_pair () {
  local old="$1" new="$2"
  if [[ -L "$old" ]]; then
    [[ "$old" -ef "$new" ]] && return 0
    printf '  [ WARN ] %s is a symlink that does not lead to %s: not migrated\n' "$old" "$new" >&2
    return 0
  fi
  [[ -e "$old" ]] || return 0
  if [[ ! -d "$old" ]]; then
    printf '  [ WARN ] %s is not a directory: not moved to %s\n' "$old" "$new" >&2
    return 0
  fi
  if [[ -e "$new" || -L "$new" ]]; then
    printf '  [ WARN ] both %s and %s exist: nothing was moved; merge them by hand and remove the old one\n' "$old" "$new" >&2
    return 0
  fi
  if [[ ${#DRY_RUN_ARGS[@]} -gt 0 ]]; then
    printf '  [ .. ] would move %s to %s and leave a symlink\n' "$old" "$new"
    return 0
  fi
  if ! mv "$old" "$new"; then
    printf '  [ WARN ] could not move %s to %s: not migrated\n' "$old" "$new" >&2
    return 0
  fi
  if ln -s "$(basename "$new")" "$old"; then
    printf '  [ OK ] moved %s to %s; left a symlink %s -> %s\n' "$old" "$new" "$old" "$(basename "$new")"
  else
    printf '  [ WARN ] moved %s to %s but could not link the old name: rerun, or link it by hand\n' "$old" "$new" >&2
  fi
}

# Removes the symlinks that still lead into a clone that is gone: only in the directories the installers link into
# (depth 1), only when the link is dangling and its text names a legacy location or a previous root that no longer
# is a clone. Anything else, dangling or not, is left for the link helpers to report.
sweep_dangling_legacy_links () {
  local dir link target root file stale
  local old_roots=()
  [[ -z "$PREV_ROOT" ]] || old_roots+=("$PREV_ROOT")
  for file in "$ALIAS_FILE" "$LEGACY_ALIAS_FILE"; do
    root=$(head -n 1 "$file" 2>/dev/null || true)
    [[ -z "$root" ]] || old_roots+=("$root")
  done
  for dir in "$CLAUDE_HOME" "$CLAUDE_HOME/skills" "$HOME/.opencode" "$HOME/.config/opencode"; do
    [[ -d "$dir" ]] || continue
    # skills is a link to the repo's skills on macOS: never reach into it
    [[ "$dir" != "$CLAUDE_HOME/skills" || ! -L "$dir" ]] || continue
    while IFS= read -r -d '' link; do
      [[ ! -e "$link" ]] || continue
      target=$(readlink "$link" 2>/dev/null) || continue
      stale=0
      case "$target" in
        */agent-home|*/agent-home/*|*/.agent[s]|*/.agent[s]/*) stale=1 ;;  # legacy agent-home (the old default dir, spelled so the scan skips it)
      esac
      if [[ "$stale" == 0 ]]; then
        for root in ${old_roots[@]+"${old_roots[@]}"}; do
          [[ "$root" != "$ROOT" && ! -f "$root/kb/search-kb.sh" ]] || continue
          if [[ "$target" == "$root" || "$target" == "$root"/* ]]; then stale=1; break; fi
        done
      fi
      [[ "$stale" == 1 ]] || continue
      if [[ ${#DRY_RUN_ARGS[@]} -gt 0 ]]; then
        printf '  [ .. ] would remove dangling legacy link %s (was -> %s)\n' "$link" "$target"
      elif rm "$link"; then
        printf '  [ .. ] removed dangling legacy link %s (was -> %s)\n' "$link" "$target"
      fi
    done < <(find "$dir/" -mindepth 1 -maxdepth 1 -type l -print0
      if [[ "$dir" == "$CLAUDE_HOME" ]]; then find "$HOME" -maxdepth 1 -name .mcp.json -type l -print0; fi)
  done
}

# The config directory must not be split: when the old one still stands and the new one is absent after the
# migration, the installers would create the new one. Stop before they do (a dry run only warns, and only when
# the old one is not a plain directory that the run would move).
require_config_moved () {
  local old="$LEGACY_CONFIG_DIR" new="$HOME/.config/mnemosyne" text
  [[ ! -e "$new" && ! -L "$new" && -e "$old" ]] || return 0
  text=$(printf '%s was not moved to %s; move it by hand (mv %s %s && ln -s %s %s) and rerun' \
    "$old" "$new" "$old" "$new" "$(basename "$new")" "$old")
  if [[ ${#DRY_RUN_ARGS[@]} -gt 0 ]]; then
    [[ -L "$old" || ! -d "$old" ]] || return 0
    printf '  [ WARN ] %s\n' "$text" >&2
    return 0
  fi
  printf '  [ FAIL ] %s\n' "$text" >&2
  exit 1
}

# Runs first, only when this clone owns the install or nobody does (--adopt takes it over). Another clone's install
# migrates its own machine; two clones moving the same directories would race.
migrate_legacy_names () {
  if [[ -n "$PREV_ROOT" && "$PREV_ROOT" != "$ROOT" && "$ADOPT" != 1 ]]; then
    return 0
  fi
  migrate_dir_pair "$LEGACY_CONFIG_DIR" "$HOME/.config/mnemosyne"
  migrate_dir_pair "$LEGACY_STATE_DIR" "$HOME/.local/state/mnemosyne"
  require_config_moved
  sweep_dangling_legacy_links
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
migrate_legacy_names
detect_prev_root

# After a dry run the legacy directory is still the real one.
CONFIG_DIR="$HOME/.config/mnemosyne"
if [[ ! -e "$CONFIG_DIR" && -d "$LEGACY_CONFIG_DIR" ]]; then
  CONFIG_DIR="$LEGACY_CONFIG_DIR"
fi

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

# What the rename left on this machine, in one block: the compatibility symlinks of the moved directories and the
# plugin cache of the old plugin (the CLI keeps it after the uninstall). Printed on every run while any exists.
print_compat_left_behind () {
  local items=() item
  [[ -L "$LEGACY_CONFIG_DIR" && "$LEGACY_CONFIG_DIR" -ef "$HOME/.config/mnemosyne" ]] \
    && items+=("$LEGACY_CONFIG_DIR -> mnemosyne: a compatibility symlink; readers of the old name still work through it")
  [[ -L "$LEGACY_STATE_DIR" && "$LEGACY_STATE_DIR" -ef "$HOME/.local/state/mnemosyne" ]] \
    && items+=("$LEGACY_STATE_DIR -> mnemosyne: a compatibility symlink; readers of the old name still work through it")
  [[ -d "$LEGACY_PLUGIN_CACHE" ]] \
    && items+=("$LEGACY_PLUGIN_CACHE: the orphaned cache of the old plugin; the CLI keeps it; safe to delete once the mnemosyne plugin loads")
  [[ ${#items[@]} -gt 0 ]] || return 0
  printf '  [ .. ] left behind by the rename to mnemosyne (nothing is deleted):\n'
  for item in "${items[@]}"; do
    printf '  [ .. ]   %s\n' "$item"
  done
  return 0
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
print_compat_left_behind
print_missing_setup

echo ''
echo 'mnemosyne installed'
