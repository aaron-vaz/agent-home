#!/usr/bin/env bash
# Runs install.sh against fake homes. Never touches the real HOME.

set -euo pipefail

export GIT_CONFIG_NOSYSTEM=1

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
    "$ROOT/adapters/claude/link-skills.sh" "$ROOT/adapters/opencode/install.sh" "$ROOT/kb/install.sh" \
    "$ROOT/kb/leakcheck/leakcheck-install"
else
  echo '  shellcheck not installed, skipped'
fi

# fake claude: records each call, so the plugin step never reaches a real install
mkdir -p "$TMP/bin"
cat > "$TMP/bin/claude" <<'EOF'
#!/usr/bin/env bash
echo "$*" >> "${FAKE_CLAUDE_LOG:?}"
# like the real one, record the marketplace's absolute path in user settings
if [[ "$1 $2 $3" == "plugin marketplace add" && -f "$HOME/.claude/settings.json" ]]; then
  updated=$(jq --arg p "$4" '.extraKnownMarketplaces["agent-home"] = {source: {source: "directory", path: $p}}' "$HOME/.claude/settings.json")
  printf '%s\n' "$updated" > "$HOME/.claude/settings.json"
fi
EOF
chmod +x "$TMP/bin/claude"
export AGENT_HOME_CLAUDE_BIN="$TMP/bin/claude" FAKE_CLAUDE_LOG="$TMP/claude.log"
: > "$FAKE_CLAUDE_LOG"

make_home () { # fake home dir
  local home="$1"
  mkdir -p "$home/.agents"
  git -C "$ROOT" ls-files -co --exclude-standard -z | (cd "$ROOT" && cpio -pdm0 "$home/.agents" 2>/dev/null)
}
snapshot () { find "$1" -path "$1/.agents/kb/private" -prune -o -ls | sed "s|$1|HOME|g" | sort; }  # default-layout fixture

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
check 'dry run does not call claude' test ! -s "$FAKE_CLAUDE_LOG"
check 'dry run says would install the plugin' grep -q 'would add the marketplace' "$TMP/dry.out"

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

check 'marketplace added from the repo root' grep -qx "plugin marketplace add $A --scope user" "$FAKE_CLAUDE_LOG"
check 'repo settings.json left as it was (no machine path)' cmp -s "$ROOT/adapters/claude/settings.json" "$C/settings.json"
check 'hooks plugin installed' grep -qx 'plugin install agent-home@agent-home --scope user' "$FAKE_CLAUDE_LOG"
check 'settings.json enables the plugin' jq -e '.enabledPlugins["agent-home@agent-home"] == true' "$C/settings.json"
check 'settings.json has no hooks (they are in the plugin)' jq -e 'has("hooks") | not' "$C/settings.json"
check 'marketplace source is the plugin dir' test -f "$A/$(jq -r '.plugins[] | select(.name == "agent-home") | .source' "$A/.claude-plugin/marketplace.json")/.claude-plugin/plugin.json"
missing=$(jq -r '.hooks[][].hooks[].command // empty' "$C/plugin/hooks/hooks.json" \
  | grep -o '"${CLAUDE_PLUGIN_ROOT}"/[^ ]*' | sed 's|"${CLAUDE_PLUGIN_ROOT}"|'"$C/plugin"'|' \
  | while read -r f; do [[ -f "$f" ]] || echo "$f"; done)
if [[ -z "$missing" ]]; then pass 'every plugin hook script exists'; else fail "plugin hook scripts missing: $missing"; fi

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
HOME="$H2" "$H2/.agents/install.sh" > "$TMP/home2.out" 2>&1 || fail 'install.sh failed in home2'  # default-layout fixture
check 'regular file README.md untouched' test "$(cat "$H2/.claude/README.md")" = mine
check 'README.md still a regular file' test ! -L "$H2/.claude/README.md"
check 'warning for README.md' grep -q "README.md exists and is not a symlink" "$TMP/home2.out"
check 'foreign symlink untouched' test "$(readlink "$H2/.claude/settings.json")" = /elsewhere
check 'warning for foreign symlink' grep -q 'settings.json is a symlink to /elsewhere' "$TMP/home2.out"
check 'AGENTS.md load-twice warning' grep -q 'load twice' "$TMP/home2.out"
check 'AGENTS.md left in place' test "$(cat "$H2/.claude/AGENTS.md")" = mine
check 'missing private-url warning' grep -q 'private-url does not exist' "$TMP/home2.out"
check 'kb/private not created' test ! -e "$H2/.agents/kb/private"  # default-layout fixture
check 'other links still made' test -L "$H2/.claude/CLAUDE.md"

echo '== root outside ~/.agents'  # default-layout fixture
H3="$TMP/home3"
mkdir -p "$H3/.claude"
make_home "$H3"
mv "$H3/.agents" "$H3/elsewhere"
HOME="$H3" AGENT_HOME_CLAUDE_BIN="$TMP/no-such-claude" "$H3/elsewhere/install.sh" > "$TMP/home3.out" 2>&1 || fail 'install.sh failed in home3'
check 'no claude: plugin step only warns' grep -q 'hooks plugin not installed' "$TMP/home3.out"
ELSEWHERE=$(cd "$H3/elsewhere" && pwd -P)
check 'a root outside ~/.agents with no alias is reported, not warned about' grep -q "installed from $ELSEWHERE" "$TMP/home3.out"  # default-layout fixture
check 'no root warning without a registered alias' bash -c '! grep -q "already installed from" "$1"' _ "$TMP/home3.out"
check 'the alias file names the root' test "$(cat "$H3/.config/agent-home/root")" = "$ELSEWHERE"
check 'the alias file is mode 644' test "$(ls -l "$H3/.config/agent-home/root" | cut -c1-10)" = '-rw-r--r--'
check 'links point into the clone' test "$(readlink "$H3/.claude/CLAUDE.md")" = "$ELSEWHERE/adapters/claude/CLAUDE.md"

echo '== second clone while the alias names another root'
cp -R "$H3/elsewhere" "$H3/second"
SECOND=$(cd "$H3/second" && pwd -P)
ALIAS_BEFORE=$(cat "$H3/.config/agent-home/root")
HOME="$H3" AGENT_HOME_CLAUDE_BIN="$TMP/no-such-claude" "$H3/second/install.sh" > "$TMP/home3b.out" 2>&1 || fail 'second clone install.sh failed in home3'
check 'warns that another root is installed and names the switch' grep -q "already installed from $ELSEWHERE.*$SECOND/install.sh --adopt" "$TMP/home3b.out"
check 'existing links to the other root are left alone' test "$(readlink "$H3/.claude/CLAUDE.md")" = "$ELSEWHERE/adapters/claude/CLAUDE.md"
check 'the skipped link is reported as another agent-home root' grep -q 'another agent-home root' "$TMP/home3b.out"
check 'the alias file is not taken over' test "$(cat "$H3/.config/agent-home/root")" = "$ALIAS_BEFORE"

echo '== second clone once the alias names it'
printf '%s\n' "$SECOND" > "$H3/.config/agent-home/root"
HOME="$H3" AGENT_HOME_CLAUDE_BIN="$TMP/no-such-claude" "$H3/second/install.sh" > "$TMP/home3c.out" 2>&1 || fail 'registered second clone install.sh failed in home3'
check 'links move to the registered clone' test "$(readlink "$H3/.claude/CLAUDE.md")" = "$SECOND/adapters/claude/CLAUDE.md"
check 'no root warning for the registered clone' bash -c '! grep -q "already installed from" "$1"' _ "$TMP/home3c.out"

echo '== leak-check hook step'
check 'no public-repos list: hint printed' grep -q 'leak-check pre-push hook: list repos' "$TMP/home2.out"
check 'no public-repos list: nothing created' test ! -e "$H2/.config/agent-home/public-repos"
H4="$TMP/home4"
make_home "$H4"
mkdir -p "$H4/.claude" "$H4/.config/agent-home" "$TMP/pubrepo"
git -C "$TMP/pubrepo" init -q
echo "$TMP/pubrepo" > "$H4/.config/agent-home/public-repos"
HOME="$H4" "$H4/.agents/install.sh" --dry-run > "$TMP/home4-dry.out" 2>&1 || fail 'dry run failed in home4'  # default-layout fixture
check 'dry run does not link the hook' test ! -e "$TMP/pubrepo/.git/hooks/pre-push"
check 'dry run says would link the hook' grep -q 'would link .*pre-push' "$TMP/home4-dry.out"
HOME="$H4" "$H4/.agents/install.sh" > "$TMP/home4.out" 2>&1 || fail 'install.sh failed in home4'  # default-layout fixture
check 'pre-push hook linked' test "$(readlink "$TMP/pubrepo/.git/hooks/pre-push")" = "$(cd "$H4/.agents" && pwd -P)/kb/leakcheck/pre-push"
HOME="$H4" "$H4/.agents/install.sh" > "$TMP/home4b.out" 2>&1 || fail 'second install.sh failed in home4'  # default-layout fixture
check 'second run: hook already installed' grep -q 'already installed' "$TMP/home4b.out"

echo '== dangling hook link'
PUB="$TMP/pubrepo"
HK="$PUB/.git/hooks/pre-push"
LI="$H4/.agents/kb/leakcheck/leakcheck-install"  # default-layout fixture
rm -f "$HK"
ln -s "$TMP/moved-away/kb/leakcheck/pre-push" "$HK"
rc=0; HOME="$H4" "$LI" status "$PUB" > "$TMP/status-broken.out" 2>&1 || rc=$?
check 'status reports BROKEN for a dangling link' grep -q 'BROKEN' "$TMP/status-broken.out"
check 'status exits non-zero for a dangling link' test "$rc" -ne 0
rc=0; HOME="$H4" "$LI" install "$PUB" > "$TMP/relink.out" 2>&1 || rc=$?
check 'install relinks a stale link' grep -q 'relinked' "$TMP/relink.out"
check 'relink message shows the old target' grep -qF "was $TMP/moved-away/kb/leakcheck/pre-push" "$TMP/relink.out"
check 'install after a stale link exits 0' test "$rc" -eq 0
check 'relinked hook points at this agent-home' test "$(readlink "$HK")" = "$(cd "$H4/.agents" && pwd -P)/kb/leakcheck/pre-push"
rc=0; HOME="$H4" "$LI" status "$PUB" > "$TMP/status-ok.out" 2>&1 || rc=$?
check 'status is clean after relink' test "$rc" -eq 0
rm -f "$HK"
rc=0; HOME="$H4" "$LI" status "$PUB" > "$TMP/status-none.out" 2>&1 || rc=$?
check 'status exits non-zero when not installed' test "$rc" -ne 0
echo '#!/bin/sh' > "$PUB/.git/hooks/pre-push.chained"
rc=0; HOME="$H4" "$LI" install "$PUB" > "$TMP/orphan.out" 2>&1 || rc=$?
check 'install refuses an orphan pre-push.chained' test "$rc" -ne 0
check 'orphan refusal creates no link' test ! -e "$HK"
rm -f "$PUB/.git/hooks/pre-push.chained"

echo "Passed: $PASS, Failed: $FAIL"
[[ "$FAIL" -eq 0 ]]
