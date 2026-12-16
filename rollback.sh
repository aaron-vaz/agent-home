#!/usr/bin/env bash
#
# Undoes cutover.sh. Usage: rollback.sh <backup-meta-dir> [--dry-run]
#
# Removes the contract links that point into ~/.agents, moves the new ~/.agents to
# ~/.agents.failed-<ts> (never deleted), moves ~/.agents.pre-move-<ts> back, and
# recreates the old links recorded in the meta dir. Refuses if the backup is gone.

set -euo pipefail

META=""
DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    -*) echo "unknown argument: $arg" >&2; exit 2 ;;
    *) META="$arg" ;;
  esac
done
[[ -n "$META" ]] || { echo "usage: rollback.sh <backup-meta-dir> [--dry-run]" >&2; exit 2; }

die () { printf 'ABORT: %s\n' "$1" >&2; exit 1; }
say () { printf '  %s\n' "$1"; }
step () { printf '\n== %s\n' "$1"; }
run () {
  if [[ "$DRY_RUN" == 1 ]]; then
    printf '  would: %s\n' "$*"
  else
    "$@"
  fi
}

[[ -d "$META" ]] || die "$META is not a directory"
META=$(cd "$META" && pwd -P)
for f in home pre-move-path links.tsv; do
  [[ -f "$META/$f" ]] || die "$META/$f is missing; not a cutover backup"
done
[[ "$(cat "$META/home")" == "$HOME" ]] || die "backup was made for HOME=$(cat "$META/home"), this is HOME=$HOME"

if [[ -e "$META/rolled-back" ]]; then
  echo "already rolled back ($META/rolled-back)"
  exit 0
fi

TS=$(date +%Y%m%d-%H%M%S)
AGENTS="$HOME/.agents"
PRE=$(cat "$META/pre-move-path")
FAILED="$HOME/.agents.failed-$TS"
SWAPPED=0
if [[ -e "$META/swapped" ]]; then
  SWAPPED=1
  [[ -d "$PRE" ]] || die "the backup $PRE is gone; nothing to restore"
elif [[ -d "$PRE" ]]; then
  # "swapping" marker, or ~/.agents missing: the first mv happened, the second may not have
  if [[ -e "$META/swapping" || ( ! -e "$AGENTS" && ! -L "$AGENTS" ) ]]; then SWAPPED=1; fi
elif [[ ! -e "$AGENTS" && ! -L "$AGENTS" ]]; then
  die "~/.agents is missing and the backup $PRE is gone; nothing to restore"
fi
AGENTS_REAL=$(cd "$AGENTS" 2>/dev/null && pwd -P || echo "$AGENTS")

into_agents () {
  case "$1" in
    "$AGENTS"|"$AGENTS/"*|"$AGENTS_REAL"|"$AGENTS_REAL/"*) return 0 ;;
  esac
  return 1
}

contract_paths () {
  local f d
  for f in CLAUDE.md persona.md settings.json mcp.json README.md agents hooks rules references scripts startup workflows tests skills kb; do
    echo "$HOME/.claude/$f"
  done
  echo "$HOME/.mcp.json"
  echo "$HOME/.opencode/kb"
  for f in AGENTS.md settings.json opencode.json oh-my-opencode.json skills kb snippet learnings; do
    echo "$HOME/.config/opencode/$f"
  done
  if [[ -d "$HOME/.claude/skills" && ! -L "$HOME/.claude/skills" ]]; then
    for d in "$HOME/.claude/skills"/*; do echo "$d"; done
  fi
}

step '1. remove the links that point into ~/.agents'
while IFS= read -r p; do
  [[ -L "$p" ]] || continue
  into_agents "$(readlink "$p")" || continue
  say "remove $p -> $(readlink "$p")"
  run rm "$p"
done < <(contract_paths)
# off macOS the install made ~/.claude/skills a real directory of per-skill links; empty now, it would block the old link in step 4
if [[ -d "$HOME/.claude/skills" && ! -L "$HOME/.claude/skills" ]]; then
  run rmdir "$HOME/.claude/skills" 2>/dev/null || true
fi

step '2. restore ~/.agents'
if [[ "$SWAPPED" == 1 ]]; then
  if [[ -e "$AGENTS/kb/private/.git" && -e "$PRE/kb/private/.git" ]]; then
    new_head=$(git -C "$AGENTS/kb/private" rev-parse HEAD 2>/dev/null || true)
    old_head=$(git -C "$PRE/kb/private" rev-parse HEAD 2>/dev/null || true)
    if [[ "$new_head" != "$old_head" ]]; then
      say "WARNING: kb/private moved on since the cutover ($old_head -> $new_head); the newer commits stay in $FAILED/kb/private"
    fi
  fi
  if [[ -e "$AGENTS" || -L "$AGENTS" ]]; then
    run mv "$AGENTS" "$FAILED"
  fi
  run mv "$PRE" "$AGENTS"
  for leftover in "$AGENTS".new-*; do
    [[ -e "$leftover" ]] || continue
    say "leftover clone from the cutover, not touched: $leftover"
  done
else
  say "the cutover stopped before the swap; ~/.agents is still the old tree"
fi

step '3. put back the files the install moved aside'
if [[ -f "$META/moved-aside.tsv" ]]; then
  while IFS=$'\t' read -r dst backup; do
    [[ -n "$dst" ]] || continue
    if [[ ! -e "$backup" && ! -L "$backup" ]]; then
      say "WARNING: $backup is gone, $dst not restored"
      continue
    fi
    if [[ -L "$dst" ]] && into_agents "$(readlink "$dst")"; then run rm "$dst"; fi
    if [[ "$DRY_RUN" != 1 && ( -e "$dst" || -L "$dst" ) ]]; then
      say "WARNING: $dst exists, left alone (the old file stays at $backup)"
      continue
    fi
    say "restore $dst from $backup"
    run mv "$backup" "$dst"
  done < "$META/moved-aside.tsv"
fi

step '4. recreate the old links'
while IFS=$'\t' read -r path target; do
  [[ -n "$path" ]] || continue
  if [[ -L "$path" ]]; then
    if [[ "$(readlink "$path")" == "$target" ]]; then
      say "ok: $path already -> $target"
    else
      say "WARNING: $path is a link to $(readlink "$path"), left alone (was -> $target)"
    fi
  elif [[ -e "$path" ]]; then
    say "WARNING: $path exists and is not a link, left alone (was -> $target)"
  elif [[ ! -d "$(dirname "$path")" ]]; then
    say "WARNING: $(dirname "$path") is gone, $path not recreated"
  else
    say "link $path -> $target"
    run ln -s "$target" "$path"
  fi
done < "$META/links.tsv"

if [[ "$DRY_RUN" != 1 ]]; then
  touch "$META/rolled-back"
  echo ''
  echo 'rolled back'
  if [[ "$SWAPPED" == 1 ]]; then echo "  the agent-home tree is kept at $FAILED"; fi
fi
