#!/usr/bin/env bash
# Runs install.sh against fake homes. Never touches the real HOME.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
PASS=0
FAIL=0
TMP=$(cd "$(mktemp -d)" && pwd -P)
trap 'rm -rf "$TMP"' EXIT

pass () { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail () { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }
check () { # description, command...
  local desc="$1"; shift
  if "$@" >/dev/null 2>&1; then pass "$desc"; else fail "$desc"; fi
}

if command -v shellcheck >/dev/null 2>&1; then
  check 'shellcheck' shellcheck "$ROOT/install.sh" "$ROOT/adapters/claude/install.sh" \
    "$ROOT/adapters/claude/link-skills.sh" "$ROOT/adapters/opencode/install.sh" "$ROOT/kb/install.sh"
else
  echo '  shellcheck not installed, skipped'
fi

make_home () { # fake home dir
  local home="$1"
  mkdir -p "$home/.agents"
  git -C "$ROOT" ls-files -co --exclude-standard -z | (cd "$ROOT" && cpio -pdm0 "$home/.agents" 2>/dev/null)
}
snapshot () { find "$1" -path "$1/.agents/kb/private" -prune -o -ls | sed "s|$1|HOME|g" | sort; }

H1="$TMP/home1"
make_home "$H1"
mkdir -p "$H1/.claude" "$H1/.opencode" "$H1/.config/opencode" "$H1/.config/agent-home"

mkdir -p "$TMP/privsrc"
git -C "$TMP/privsrc" init -q
echo '# private' > "$TMP/privsrc/note.md"
git -C "$TMP/privsrc" add note.md
git -C "$TMP/privsrc" -c user.name=t -c user.email=t@example.invalid commit -q -m init
git clone -q --bare "$TMP/privsrc" "$TMP/private.git"
echo "$TMP/private.git" > "$H1/.config/agent-home/private-url"

A="$H1/.agents"
echo '== dry run'
before=$(snapshot "$H1")
HOME="$H1" "$A/install.sh" --dry-run > "$TMP/dry.out" 2>&1 || true
after=$(snapshot "$H1")
if [[ "$before" == "$after" ]]; then pass 'dry run changes nothing'; else fail 'dry run changed the filesystem'; fi
check 'dry run printed "would link"' grep -q 'would link' "$TMP/dry.out"

echo '== real run'
HOME="$H1" "$A/install.sh" > "$TMP/run1.out" 2>&1 || fail 'install.sh failed'

expect_link () { # link path, expected target
  local link="$1" target="$2"
  if [[ -L "$link" && "$(readlink "$link")" == "$target" && -e "$link" ]]; then
    pass "$link -> $target"
  else
    fail "$link should link to $target"
  fi
}
C="$A/adapters/claude"
expect_link "$H1/.claude/CLAUDE.md" "$C/CLAUDE.md"
expect_link "$H1/.claude/persona.md" "$A/global/persona.md"
for f in settings.json mcp.json README.md; do expect_link "$H1/.claude/$f" "$C/$f"; done
for d in agents hooks rules references scripts startup tests workflows; do expect_link "$H1/.claude/$d" "$C/$d"; done
expect_link "$H1/.claude/skills" "$A/skills"
expect_link "$H1/.claude/kb" "$A/kb"
expect_link "$H1/.mcp.json" "$C/mcp.json"
expect_link "$H1/.opencode/kb" "$A/kb"
O="$A/adapters/opencode"
for f in AGENTS.md settings.json opencode.json; do expect_link "$H1/.config/opencode/$f" "$O/$f"; done
for d in skills snippet learnings; do expect_link "$H1/.config/opencode/$d" "$O/$d"; done
for d in sessions learnings logs ideas costs; do check "~/.claude/$d exists" test -d "$H1/.claude/$d"; done
check 'no ~/.claude/AGENTS.md' test ! -e "$H1/.claude/AGENTS.md"
check 'no ~/.claude/.gitignore' test ! -e "$H1/.claude/.gitignore"
check 'kb/private is a git clone' git -C "$A/kb/private" rev-parse --git-dir
check 'kb/private has the private file' test -f "$A/kb/private/note.md"
check 'CLAUDE.md imports resolve against the link target' test -f "$(dirname "$(readlink "$H1/.claude/CLAUDE.md")")/../../global/AGENTS.md"

echo '== second run'
before=$(snapshot "$H1")
HOME="$H1" "$A/install.sh" > "$TMP/run2.out" 2>&1 || fail 'second install.sh failed'
after=$(snapshot "$H1")
if [[ "$before" == "$after" ]]; then pass 'second run changes nothing'; else fail 'second run changed the filesystem'; fi
check 'second run says already linked' grep -q 'ok, already linked' "$TMP/run2.out"
if grep -v 'already linked' "$TMP/run2.out" | grep -q ' linked$'; then fail 'second run created a link'; else pass 'second run created no link'; fi

echo '== KB search'
if HOME="$H1" "$A/kb/search-kb.sh" --no-private --type feedback --brief > "$TMP/search.out" 2>&1 && [[ -s "$TMP/search.out" ]]; then
  pass 'search-kb.sh returns rows'
else
  fail 'search-kb.sh returned nothing or failed'
fi

echo '== conflicts and missing private-url'
H2="$TMP/home2"
make_home "$H2"
mkdir -p "$H2/.claude"
echo 'mine' > "$H2/.claude/README.md"
ln -s /elsewhere "$H2/.claude/settings.json"
echo 'mine' > "$H2/.claude/AGENTS.md"
HOME="$H2" "$H2/.agents/install.sh" > "$TMP/home2.out" 2>&1 || fail 'install.sh failed in home2'
check 'regular file README.md untouched' test "$(cat "$H2/.claude/README.md")" = mine
check 'README.md still a regular file' test ! -L "$H2/.claude/README.md"
check 'warning for README.md' grep -q "README.md exists and is not a symlink" "$TMP/home2.out"
check 'foreign symlink untouched' test "$(readlink "$H2/.claude/settings.json")" = /elsewhere
check 'warning for foreign symlink' grep -q 'settings.json is a symlink to /elsewhere' "$TMP/home2.out"
check 'AGENTS.md load-twice warning' grep -q 'load twice' "$TMP/home2.out"
check 'AGENTS.md left in place' test "$(cat "$H2/.claude/AGENTS.md")" = mine
check 'missing private-url warning' grep -q 'private-url does not exist' "$TMP/home2.out"
check 'kb/private not created' test ! -e "$H2/.agents/kb/private"
check 'other links still made' test -L "$H2/.claude/CLAUDE.md"

echo '== root outside ~/.agents'
H3="$TMP/home3"
mkdir -p "$H3/.claude"
make_home "$H3"
mv "$H3/.agents" "$H3/elsewhere"
HOME="$H3" "$H3/elsewhere/install.sh" > "$TMP/home3.out" 2>&1 || fail 'install.sh failed in home3'
check 'warns when root is not ~/.agents' grep -q 'hooks expect the KB at ~/.agents/kb' "$TMP/home3.out"

echo "Passed: $PASS, Failed: $FAIL"
[[ "$FAIL" -eq 0 ]]
