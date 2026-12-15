#!/usr/bin/env bash
#
# Knowledge base links and private store. Usage: install.sh [--dry-run]
# Run by the repo-root install.sh; safe to run on its own.
#
# The KB is harness-agnostic: one store at ROOT/kb (ROOT is ~/.agents), and each
# harness gets a symlink to it. Adding a harness means adding a link here.
#
#   ROOT/kb/entries/   PUBLIC store, tracked
#   ROOT/kb/private/   PRIVATE store: a separate git clone, ignored here. It is
#                      cloned from the URL in ~/.config/agent-home/private-url.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
KB_SRC="$ROOT/kb"

DRY_RUN=0
for arg in "$@"; do
  [[ "$arg" == --dry-run ]] && DRY_RUN=1
done
[[ -n "${AGENT_HOME_DRY_RUN:-}" && "${AGENT_HOME_DRY_RUN}" != 0 ]] && DRY_RUN=1

info ()    { printf '\r  [ \033[00;34m..\033[0m ] %s\n' "$1"; }
success () { printf '\r\033[2K  [ \033[00;32mOK\033[0m ] %s\n' "$1"; }
warn ()    { printf '\r  [ \033[00;33mWARN\033[0m ] %s\n' "$1" >&2; }

# Link $2 -> $1. Never replaces anything it did not create: a regular file or
# directory, or a symlink to another target, is skipped with a warning.
link_one () {
  local src="$1" dst="$2" current
  if [[ -L "$dst" ]]; then
    current=$(readlink "$dst")
    if [[ "$current" == "$src" ]]; then
      success "$dst: ok, already linked"
    else
      warn "$dst is a symlink to $current, not $src; skipped"
    fi
    return 0
  fi
  if [[ -e "$dst" ]]; then
    warn "$dst exists and is not a symlink; skipped"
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
url_file="$HOME/.config/agent-home/private-url"
if [[ -e "$KB_SRC/private" ]]; then
  success 'kb/private: ok, exists, left alone'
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
