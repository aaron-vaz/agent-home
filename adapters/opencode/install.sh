#!/usr/bin/env bash
#
# opencode links. Usage: install.sh [--dry-run]
# Run by the repo-root install.sh; safe to run on its own.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd -P)
# Config dir: the new one when it exists, else the legacy one when it exists, else the new one.
CONFIG_DIR="$HOME/.config/mnemosyne"
if [[ ! -d "$CONFIG_DIR" && -d "$HOME/.config/agent-home" ]]; then CONFIG_DIR="$HOME/.config/agent-home"; fi # legacy agent-home
# The root that owns the links: the repo-root install.sh sets it (the previous root, or this clone on a fresh machine or --adopt); run alone, the alias file names it.
OWNER_ROOT="${MNEMOSYNE_OWNER_ROOT-$(head -n 1 "$CONFIG_DIR/root" 2>/dev/null || true)}"
OPENCODE_SRC="$ROOT/adapters/opencode"
OPENCODE_HOME="$HOME/.config/opencode"

DRY_RUN=0
for arg in "$@"; do
  [[ "$arg" == --dry-run ]] && DRY_RUN=1
done
[[ -n "${MNEMOSYNE_DRY_RUN:-}" && "${MNEMOSYNE_DRY_RUN}" != 0 ]] && DRY_RUN=1

info ()    { printf '\r  [ \033[00;34m..\033[0m ] %s\n' "$1"; }
success () { printf '\r\033[2K  [ \033[00;32mOK\033[0m ] %s\n' "$1"; }
warn ()    { printf '\r  [ \033[00;33mWARN\033[0m ] %s\n' "$1" >&2; }
# The repo-root install.sh already warned once that another root owns the install; its children only report.
other_root_note () { if [[ -n "${MNEMOSYNE_OWNER_ROOT+set}" ]]; then info "$1"; else warn "$1"; fi; }

# Link $2 -> $1. Never replaces anything it did not create: a regular file or
# directory, or a symlink to another target, is skipped with a warning.
# True when $1 is another mnemosyne clone's link for the item $2 is (same path below the root).
other_root_link () {
  local current="$1" src="$2" rel="${2#"$ROOT"/}"
  [[ "$current" != "$src" && "$current" == */"$rel" && -f "${current%/"$rel"}/kb/search-kb.sh" ]]
}

# True when $1, the text of a dangling link, names a clone that is gone: a legacy location, or this item's path below some root.
stale_clone_link () {
  local current="$1" rel="${2#"$ROOT"/}"
  case "$current" in
    */agent-home|*/agent-home/*|*/.agent[s]|*/.agent[s]/*) return 0 ;;  # legacy agent-home (the old default dir, spelled so the scan skips it)
  esac
  [[ "$current" == */"$rel" ]]
}

link_one () {
  local src="$1" dst="$2" current
  if [[ -L "$dst" ]]; then
    current=$(readlink "$dst")
    if [[ "$current" == "$src" ]]; then
      success "$dst: ok, already linked"
    elif other_root_link "$current" "$src"; then
      # Only the clone that owns the links may take them over from another clone.
      if [[ "$OWNER_ROOT" != "$ROOT" ]]; then
        other_root_note "$dst is a symlink to $current, another mnemosyne root, not $src; skipped"
      elif [[ "$DRY_RUN" == 1 ]]; then
        info "would relink $dst -> $src (was $current)"
      else
        ln -sfn "$src" "$dst"
        success "$dst -> $src relinked (was $current)"
      fi
    elif [[ ! -e "$dst" && ( -z "$OWNER_ROOT" || "$OWNER_ROOT" == "$ROOT" ) ]] && stale_clone_link "$current" "$src"; then
      if [[ "$DRY_RUN" == 1 ]]; then
        info "would replace dangling link $dst (was -> $current)"
      else
        ln -sfn "$src" "$dst"
        info "replaced dangling link $dst (was -> $current)"
      fi
    else
      warn "$dst is a symlink to $current, not $src; skipped"
    fi
    return 0
  fi
  if [[ -e "$dst" ]]; then
    warn "$dst exists and is not a symlink; skipped"
    return 0
  fi
  if [[ -n "$OWNER_ROOT" && "$OWNER_ROOT" != "$ROOT" ]]; then
    info "$dst is not linked: mnemosyne is installed from $OWNER_ROOT, not $ROOT"
    return 0
  fi
  if [[ "$DRY_RUN" == 1 ]]; then
    info "would link $dst -> $src"
    return 0
  fi
  ln -s "$src" "$dst"
  success "$dst -> $src linked"
}

echo ''
if [[ ! -d "$OPENCODE_HOME" ]] && ! command -v opencode >/dev/null 2>&1; then
  info 'opencode not set up, skipped'
  exit 0
fi
info 'setting up opencode config directory'
if [[ "$DRY_RUN" != 1 ]]; then
  mkdir -p "$OPENCODE_HOME"
fi

# Omarchy writes its own opencode.json as a regular file; keep it once as
# <name>.pre-mnemosyne (a move, not a delete) before the link takes its place.
link_file () {
  local src="$1" target="$2" backup
  if [[ -f "$target" && ! -L "$target" && ( -z "$OWNER_ROOT" || "$OWNER_ROOT" == "$ROOT" ) ]]; then
    backup="$target.pre-mnemosyne"
    if [[ -e "$backup" || -L "$backup" ]]; then
      backup="$backup.$(date +%Y%m%d%H%M%S)"
    fi
    if [[ "$DRY_RUN" == 1 ]]; then
      info "would move existing $target to $backup"
    else
      mv "$target" "$backup"
      info "moved existing $target to $backup"
    fi
  fi
  if [[ "$DRY_RUN" == 1 && ! -d "$OPENCODE_HOME" ]]; then
    info "would link $target -> $src"
    return 0
  fi
  link_one "$src" "$target"
}

for f in AGENTS.md settings.json opencode.json; do
  if [[ -f "$OPENCODE_SRC/$f" ]]; then
    link_file "$OPENCODE_SRC/$f" "$OPENCODE_HOME/$f"
  fi
done

for d in skills snippet learnings; do
  if [[ -d "$OPENCODE_SRC/$d" ]]; then
    link_one "$OPENCODE_SRC/$d" "$OPENCODE_HOME/$d"
  fi
done

success 'opencode configuration installed'
