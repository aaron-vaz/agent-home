#!/usr/bin/env bash
#
# Knowledge base links and private store. Usage: install.sh [--dry-run]
# Run by the repo-root install.sh; safe to run on its own.
#
# The KB is harness-agnostic: one store at ROOT/kb (ROOT is the clone this script is in), and each
# harness gets a symlink to it. Adding a harness means adding a link here.
#
#   ROOT/kb/entries/   PUBLIC store, tracked
#   ROOT/kb/private/   PRIVATE store: a separate git clone, ignored here. It is
#                      cloned from the URL in ~/.config/mnemosyne/private-url.
#
# MNEMOSYNE_PRIVATE_FROM=<old store path> is set by the repo-root install.sh during --adopt while it plans to move the
# previous root's private store into ROOT/kb/private after the installers finish. Then this script skips its clone,
# so a second, fresh store never starts beside the one that is moving. Do not set it by hand.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
# Config dir: the new one when it exists, else the legacy one when it exists, else the new one.
CONFIG_DIR="$HOME/.config/mnemosyne"
if [[ ! -d "$CONFIG_DIR" && -d "$HOME/.config/agent-home" ]]; then CONFIG_DIR="$HOME/.config/agent-home"; fi # legacy agent-home
# The root that owns the links: the repo-root install.sh sets it (the previous root, or this clone on a fresh machine or --adopt); run alone, the alias file names it.
OWNER_ROOT="${MNEMOSYNE_OWNER_ROOT-$(head -n 1 "$CONFIG_DIR/root" 2>/dev/null || true)}"
KB_SRC="$ROOT/kb"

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

info 'setting up the shared knowledge base'

for harness in "$HOME/.claude" "$HOME/.opencode"; do
  if [[ -d "$harness" ]]; then
    link_one "$KB_SRC" "$harness/kb"
  fi
done

# Private store: a nested clone, never part of this repo.
url_file="$CONFIG_DIR/private-url"
if [[ -e "$KB_SRC/private" ]]; then
  success 'kb/private: ok, exists, left alone'
elif [[ -n "${MNEMOSYNE_PRIVATE_FROM:-}" ]]; then
  if [[ "$DRY_RUN" == 1 ]]; then
    info "would move the private store here from $MNEMOSYNE_PRIVATE_FROM (see above)"
  else
    info "kb/private is not cloned: the private store moves here from $MNEMOSYNE_PRIVATE_FROM when the install finishes"
  fi
elif [[ -n "$OWNER_ROOT" && "$OWNER_ROOT" != "$ROOT" ]]; then
  info "kb/private is missing here; private store skipped (mnemosyne is installed from $OWNER_ROOT)"
elif [[ ! -f "$url_file" ]]; then
  warn "kb/private is missing and $url_file does not exist; private store skipped"
else
  url=$(head -n 1 "$url_file")
  if [[ -z "$url" ]]; then
    warn "$url_file is empty; private store skipped"
  elif [[ "$DRY_RUN" == 1 ]]; then
    info "would clone the private store into $KB_SRC/private"
  else
    git clone --quiet "$url" "$KB_SRC/private"
    success 'kb/private cloned'
  fi
fi

if [[ "$DRY_RUN" == 1 ]]; then
  info 'would make kb scripts executable'
else
  for s in "$KB_SRC/"*.sh; do
    [[ -e "$s" ]] || continue
    chmod +x "$s"
  done
fi

success 'knowledge base installed'
