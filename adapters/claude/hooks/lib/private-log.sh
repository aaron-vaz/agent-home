#!/bin/bash
# Sourced helper: append a line to a private, size-capped log. Never fails the caller.
# Log files hold full shell commands, so they are mode 600 and rotate to <file>.1..3.
# Env: CLAUDE_LOG_MAX_BYTES (rotation size, default 10 MiB; non-numeric or 0 is ignored).

# private_log_append <file> <line>
private_log_append() {
  local file="$1" line="$2" max size lock
  [ -n "$file" ] || return 0
  lock="$file.lock"

  max="${CLAUDE_LOG_MAX_BYTES:-10485760}"
  case "$max" in ''|*[!0-9]*) max=10485760 ;; esac
  max=$((10#$max))
  [ "$max" -gt 0 ] || max=10485760

  size=0
  [ -f "$file" ] && size=$(( $(wc -c < "$file" 2>/dev/null) + 0 )) 2>/dev/null
  if [ "$size" -ge "$max" ] 2>/dev/null; then
    # Non-blocking: a held lock means another hook is rotating, so just append.
    if mkdir "$lock" 2>/dev/null; then
      size=$(( $(wc -c < "$file" 2>/dev/null) + 0 )) 2>/dev/null
      if [ "$size" -ge "$max" ] 2>/dev/null; then
        [ -e "$file.2" ] && mv -f "$file.2" "$file.3" 2>/dev/null
        [ -e "$file.1" ] && mv -f "$file.1" "$file.2" 2>/dev/null
        mv -f "$file" "$file.1" 2>/dev/null
        chmod 600 "$file.1" "$file.2" "$file.3" 2>/dev/null
      fi
      rmdir "$lock" 2>/dev/null
    elif [ -n "$(find "$lock" -maxdepth 0 -mmin +1 2>/dev/null)" ]; then
      # A rotation that died leaves its lock behind; clear it for the next call.
      rmdir "$lock" 2>/dev/null
    fi
  fi

  ( umask 077; : >> "$file" ) 2>/dev/null
  chmod 600 "$file" 2>/dev/null
  printf '%s\n' "$line" >> "$file" 2>/dev/null
  return 0
}
