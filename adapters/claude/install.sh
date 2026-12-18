#!/usr/bin/env bash
#
# Claude Code links. Usage: install.sh [--dry-run]
# Run by the repo-root install.sh; safe to run on its own.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd -P)
# Config dir: the new one when it exists, else the legacy one when it exists, else the new one.
CONFIG_DIR="$HOME/.config/mnemosyne"
if [[ ! -d "$CONFIG_DIR" && -d "$HOME/.config/agent-home" ]]; then CONFIG_DIR="$HOME/.config/agent-home"; fi # legacy agent-home
# The root that owns the links: the repo-root install.sh sets it (the previous root, or this clone on a fresh machine or --adopt); run alone, the alias file names it.
OWNER_ROOT="${MNEMOSYNE_OWNER_ROOT-$(head -n 1 "$CONFIG_DIR/root" 2>/dev/null || true)}"
CLAUDE_SRC="$ROOT/adapters/claude"
CLAUDE_HOME="$HOME/.claude"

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
if [[ ! -d "$CLAUDE_HOME" ]]; then
  info 'no ~/.claude, Claude Code not set up'
  exit 0
fi
info 'setting up Claude Code config directory'

if [[ -e "$CLAUDE_HOME/AGENTS.md" || -L "$CLAUDE_HOME/AGENTS.md" ]]; then
  warn "$CLAUDE_HOME/AGENTS.md exists: it makes the global instructions load twice (CLAUDE.md already imports them); not removed"
fi

link_one "$CLAUDE_SRC/CLAUDE.md" "$CLAUDE_HOME/CLAUDE.md"
link_one "$ROOT/global/persona.md" "$CLAUDE_HOME/persona.md"
for f in settings.json mcp.json README.md; do
  if [[ -f "$CLAUDE_SRC/$f" ]]; then
    link_one "$CLAUDE_SRC/$f" "$CLAUDE_HOME/$f"
  fi
done

for d in agents hooks rules references scripts startup tests workflows; do
  if [[ -d "$CLAUDE_SRC/$d" ]]; then
    link_one "$CLAUDE_SRC/$d" "$CLAUDE_HOME/$d"
  fi
done

if [[ -d "$ROOT/skills" ]]; then
  if [[ "$(uname -s)" == Darwin ]]; then
    link_one "$ROOT/skills" "$CLAUDE_HOME/skills"
  else
    # one link per skill, so that others can share the directory
    if [[ "$DRY_RUN" == 1 ]]; then
      "$CLAUDE_SRC/link-skills.sh" --dry-run
    else
      "$CLAUDE_SRC/link-skills.sh"
    fi
  fi
fi

# The KB link (~/.claude/kb) is made by kb/install.sh.

for d in sessions learnings logs ideas costs; do
  if [[ -d "$CLAUDE_HOME/$d" ]]; then
    success "$d/: ok, already exists"
  elif [[ "$DRY_RUN" == 1 ]]; then
    info "would create $CLAUDE_HOME/$d"
  else
    mkdir -p "$CLAUDE_HOME/$d"
    success "$d/ created"
  fi
done

if [[ -f "$CLAUDE_SRC/mcp.json" ]]; then
  link_one "$CLAUDE_SRC/mcp.json" "$HOME/.mcp.json"
fi

# The hooks ship as a plugin (plugin/), served by the marketplace at the repo
# root. A local-directory plugin loads in place, so a pull reaches the next session.
# MNEMOSYNE_CLAUDE_BIN names the claude binary (tests use a fake one).
claude_bin="${MNEMOSYNE_CLAUDE_BIN:-claude}"
# Registered marketplace names, one per line: the list command, else the keys of known_marketplaces.json.
registered_marketplaces () {
  local names known_file="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/known_marketplaces.json"
  if names=$("$claude_bin" plugin marketplace list --json 2>/dev/null); then
    printf '%s\n' "$names" | { grep -o '"name"[[:space:]]*:[[:space:]]*"[^"]*"' || true; } | sed 's/^[^:]*:[[:space:]]*"//; s/"$//'
  elif [[ -f "$known_file" ]]; then
    { grep -o '"[^"]*"[[:space:]]*:[[:space:]]*{' "$known_file" || true; } | sed 's/^"//; s/".*//'
  fi
}

if [[ -n "$OWNER_ROOT" && "$OWNER_ROOT" != "$ROOT" ]]; then
  other_root_note "hooks plugin left as registered from $OWNER_ROOT (the mnemosyne root in use, not $ROOT; install.sh --adopt moves it)"
elif ! command -v "$claude_bin" >/dev/null 2>&1; then
  warn "no claude on PATH: hooks plugin not installed; rerun this installer once Claude Code is installed"
elif [[ "$DRY_RUN" == 1 ]]; then
  dry_registered=$(registered_marketplaces)
  if printf '%s\n' "$dry_registered" | grep -qx 'agent-home'; then # legacy agent-home
    info 'would remove the legacy marketplace agent-home' # legacy agent-home
  fi
  info "would add the marketplace at $ROOT and install mnemosyne@mnemosyne (hooks)"
else
  # marketplace add writes this machine's absolute path into user settings. When
  # those are this repo's settings.json, put its bytes back: the plugin still
  # loads from ~/.claude/plugins/known_marketplaces.json.
  settings_backup=""
  if [[ "$CLAUDE_HOME/settings.json" -ef "$CLAUDE_SRC/settings.json" ]]; then
    settings_backup=$(mktemp)
    cp "$CLAUDE_SRC/settings.json" "$settings_backup"
  fi
  registered=$(registered_marketplaces)
  if printf '%s\n' "$registered" | grep -qx 'agent-home'; then # legacy agent-home
    if "$claude_bin" plugin marketplace remove agent-home >/dev/null 2>&1; then # legacy agent-home
      info 'removed the legacy marketplace agent-home' # legacy agent-home
    else
      warn "could not remove the legacy marketplace agent-home: run '$claude_bin plugin marketplace remove agent-home'" # legacy agent-home
    fi
  fi
  if [[ "${MNEMOSYNE_ADOPT:-0}" == 1 ]] && printf '%s\n' "$registered" | grep -qx 'mnemosyne'; then
    "$claude_bin" plugin marketplace remove mnemosyne >/dev/null 2>&1 \
      || warn "could not remove the marketplace mnemosyne: run '$claude_bin plugin marketplace remove mnemosyne'"
  fi
  if "$claude_bin" plugin marketplace add "$ROOT" --scope user >/dev/null 2>&1 \
    && "$claude_bin" plugin install mnemosyne@mnemosyne --scope user >/dev/null 2>&1; then
    success 'hooks plugin mnemosyne@mnemosyne installed'
  else
    warn "hooks plugin not installed: run '$claude_bin plugin marketplace add $ROOT' and '$claude_bin plugin install mnemosyne@mnemosyne'"
  fi
  if [[ -n "$settings_backup" ]]; then
    cmp -s "$settings_backup" "$CLAUDE_SRC/settings.json" || cat "$settings_backup" > "$CLAUDE_SRC/settings.json"
    rm -f "$settings_backup"
  fi
fi

# Make scripts executable (inside the repo only)
if [[ "$DRY_RUN" == 1 ]]; then
  info 'would make hooks, scripts and tests executable'
else
  for d in hooks scripts tests; do
    for s in "$CLAUDE_SRC/$d/"*.sh; do
      [[ -e "$s" ]] || continue
      chmod +x "$s"
    done
  done
  success 'scripts made executable'
fi

success 'Claude Code configuration installed'
