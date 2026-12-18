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

# fake claude: records each call, so the plugin step never reaches a real install.
# FAKE_CLAUDE_STATE is a JSON array of {name, path}: the registered marketplaces (unset or missing: none).
# FAKE_CLAUDE_REMOVE_FAIL=1 makes `marketplace remove` fail.
mkdir -p "$TMP/bin"
cat > "$TMP/bin/claude" <<'EOF'
#!/usr/bin/env bash
echo "$*" >> "${FAKE_CLAUDE_LOG:?}"
state="${FAKE_CLAUDE_STATE:-/nonexistent}"
[[ -f "$state" ]] || state=""
touch_settings () { # like the real one, record the marketplace's absolute path in user settings
  [[ -f "$HOME/.claude/settings.json" ]] || return 0
  updated=$(jq --arg p "$1" '.extraKnownMarketplaces["mnemosyne"] = {source: {source: "directory", path: $p}}' "$HOME/.claude/settings.json")
  printf '%s\n' "$updated" > "$HOME/.claude/settings.json"
}
case "$1 $2 $3" in
  "plugin marketplace list")
    if [[ -n "$state" ]]; then cat "$state"; else echo '[]'; fi ;;
  "plugin marketplace add")
    touch_settings "$4"
    if [[ -n "$state" ]]; then
      jq --arg p "$4" '. + [{name: "mnemosyne", path: $p}]' "$state" > "$state.new" && mv "$state.new" "$state"
    fi ;;
  "plugin marketplace remove")
    touch_settings "removed"
    [[ -z "${FAKE_CLAUDE_REMOVE_FAIL:-}" ]] || exit 1
    if [[ -n "$state" ]]; then
      jq --arg n "$4" 'map(select(.name != $n))' "$state" > "$state.new" && mv "$state.new" "$state"
    fi ;;
esac
exit 0
EOF
chmod +x "$TMP/bin/claude"
export MNEMOSYNE_CLAUDE_BIN="$TMP/bin/claude" FAKE_CLAUDE_LOG="$TMP/claude.log"
: > "$FAKE_CLAUDE_LOG"

# fake launchctl, systemctl and osascript first on PATH: a fake HOME must never reach the real ones
for tool in launchctl systemctl osascript; do
  printf '#!/bin/bash\nprintf "%%s\\n" "%s $*" >> "${FAKE_SCHEDULE_LOG:?}"\n' "$tool" > "$TMP/bin/$tool"
  chmod +x "$TMP/bin/$tool"
done
export PATH="$TMP/bin:$PATH" FAKE_SCHEDULE_LOG="$TMP/schedule.log"
: > "$FAKE_SCHEDULE_LOG"
unset KB_LEARN_TEST CLAUDE_CONFIG_DIR

make_home () { # fake home dir
  local home="$1"
  mkdir -p "$home/Code/shell/mnemosyne"
  git -C "$ROOT" ls-files -co --exclude-standard -z | (cd "$ROOT" && cpio -pdm0 "$home/Code/shell/mnemosyne" 2>/dev/null)
}
snapshot () { find "$1" -path "$1/Code/shell/mnemosyne/kb/private" -prune -o -ls | sed "s|$1|HOME|g" | sort; }

H1="$TMP/home1"
make_home "$H1"
mkdir -p "$H1/.claude" "$H1/.opencode" "$H1/.config/opencode" "$H1/.config/mnemosyne"

mkdir -p "$TMP/privsrc"
git -C "$TMP/privsrc" init -q
echo '# private' > "$TMP/privsrc/note.md"
git -C "$TMP/privsrc" add note.md
git -C "$TMP/privsrc" -c user.name=t -c user.email=t@example.invalid commit -q -m init
git clone -q --bare "$TMP/privsrc" "$TMP/private.git"
echo "$TMP/private.git" > "$H1/.config/mnemosyne/private-url"

A="$H1/Code/shell/mnemosyne"
echo '== dry run'
before=$(snapshot "$H1")
HOME="$H1" "$A/install.sh" --dry-run > "$TMP/dry.out" 2>&1 || true
after=$(snapshot "$H1")
if [[ "$before" == "$after" ]]; then pass 'dry run changes nothing'; else fail 'dry run changed the filesystem'; fi
check 'dry run printed "would link"' grep -q 'would link' "$TMP/dry.out"
check 'dry run only lists the marketplaces' bash -c '[[ "$(cat "$1")" == "plugin marketplace list --json" ]]' _ "$FAKE_CLAUDE_LOG"
check 'dry run says would install the plugin' grep -q 'would add the marketplace' "$TMP/dry.out"
check 'dry run lists the schedule step' grep -q 'would write .*dev.mnemosyne.kb-learn.plist' "$TMP/dry.out"
check 'dry run creates no job file' test ! -e "$H1/Library/LaunchAgents"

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
if [[ "$(uname -s)" == Darwin ]]; then
  expect_link "$H1/.claude/skills" "$A/skills"
else
  # off macOS install.sh runs link-skills.sh: a real directory with one link per skill
  check '~/.claude/skills is a real directory' bash -c "[[ -d '$H1/.claude/skills' && ! -L '$H1/.claude/skills' ]]"
  for skill in "$A"/skills/*; do
    [[ -e "$skill" ]] || continue
    case "$(basename "$skill")" in .*|*.bak) continue ;; esac
    expect_link "$H1/.claude/skills/$(basename "$skill")" "$skill"
  done
fi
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
check 'hooks plugin installed' grep -qx 'plugin install mnemosyne@mnemosyne --scope user' "$FAKE_CLAUDE_LOG"
check 'settings.json enables the plugin' jq -e '.enabledPlugins["mnemosyne@mnemosyne"] == true' "$C/settings.json"
check 'settings.json has no hooks (they are in the plugin)' jq -e 'has("hooks") | not' "$C/settings.json"
check 'marketplace source is the plugin dir' test -f "$A/$(jq -r '.plugins[] | select(.name == "mnemosyne") | .source' "$A/.claude-plugin/marketplace.json")/.claude-plugin/plugin.json"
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
HOME="$H2" "$H2/Code/shell/mnemosyne/install.sh" > "$TMP/home2.out" 2>&1 || fail 'install.sh failed in home2'
check 'regular file README.md untouched' test "$(cat "$H2/.claude/README.md")" = mine
check 'README.md still a regular file' test ! -L "$H2/.claude/README.md"
check 'warning for README.md' grep -q "README.md exists and is not a symlink" "$TMP/home2.out"
check 'foreign symlink untouched' test "$(readlink "$H2/.claude/settings.json")" = /elsewhere
check 'warning for foreign symlink' grep -q 'settings.json is a symlink to /elsewhere' "$TMP/home2.out"
check 'AGENTS.md load-twice warning' grep -q 'load twice' "$TMP/home2.out"
check 'AGENTS.md left in place' test "$(cat "$H2/.claude/AGENTS.md")" = mine
check 'missing private-url warning' grep -q 'private-url does not exist' "$TMP/home2.out"
check 'kb/private not created' test ! -e "$H2/Code/shell/mnemosyne/kb/private"
check 'other links still made' test -L "$H2/.claude/CLAUDE.md"

echo '== root outside ~/Code/shell/mnemosyne'
H3="$TMP/home3"
mkdir -p "$H3/.claude"
make_home "$H3"
mv "$H3/Code/shell/mnemosyne" "$H3/elsewhere"
HOME="$H3" MNEMOSYNE_CLAUDE_BIN="$TMP/no-such-claude" "$H3/elsewhere/install.sh" > "$TMP/home3.out" 2>&1 || fail 'install.sh failed in home3'
check 'no claude: plugin step only warns' grep -q 'hooks plugin not installed' "$TMP/home3.out"
ELSEWHERE=$(cd "$H3/elsewhere" && pwd -P)
check 'a root outside ~/Code/shell/mnemosyne with no alias is reported, not warned about' grep -q "installed from $ELSEWHERE" "$TMP/home3.out"
check 'no root warning without a registered alias' bash -c '! grep -q "already installed from" "$1"' _ "$TMP/home3.out"
check 'the alias file names the root' test "$(cat "$H3/.config/mnemosyne/root")" = "$ELSEWHERE"
check 'the alias file is mode 644' test "$(ls -l "$H3/.config/mnemosyne/root" | cut -c1-10)" = '-rw-r--r--'
check 'links point into the clone' test "$(readlink "$H3/.claude/CLAUDE.md")" = "$ELSEWHERE/adapters/claude/CLAUDE.md"

echo '== second clone while the alias names another root'
cp -R "$H3/elsewhere" "$H3/second"
SECOND=$(cd "$H3/second" && pwd -P)
ALIAS_BEFORE=$(cat "$H3/.config/mnemosyne/root")
HOME="$H3" MNEMOSYNE_CLAUDE_BIN="$TMP/no-such-claude" "$H3/second/install.sh" > "$TMP/home3b.out" 2>&1 || fail 'second clone install.sh failed in home3'
check 'warns that another root is installed and names the switch' grep -q "already installed from $ELSEWHERE.*$SECOND/install.sh --adopt" "$TMP/home3b.out"
check 'existing links to the other root are left alone' test "$(readlink "$H3/.claude/CLAUDE.md")" = "$ELSEWHERE/adapters/claude/CLAUDE.md"
check 'the skipped link is reported as another mnemosyne root' grep -q 'another mnemosyne root' "$TMP/home3b.out"
check 'the alias file is not taken over' test "$(cat "$H3/.config/mnemosyne/root")" = "$ALIAS_BEFORE"

echo '== second clone once the alias names it'
printf '%s\n' "$SECOND" > "$H3/.config/mnemosyne/root"
HOME="$H3" MNEMOSYNE_CLAUDE_BIN="$TMP/no-such-claude" "$H3/second/install.sh" > "$TMP/home3c.out" 2>&1 || fail 'registered second clone install.sh failed in home3'
check 'links move to the registered clone' test "$(readlink "$H3/.claude/CLAUDE.md")" = "$SECOND/adapters/claude/CLAUDE.md"
check 'no root warning for the registered clone' bash -c '! grep -q "already installed from" "$1"' _ "$TMP/home3c.out"

echo '== leak-check hook step'
check 'no public-repos list: hint printed' grep -q 'leak-check pre-push hook: list repos' "$TMP/home2.out"
check 'no public-repos list: nothing created' test ! -e "$H2/.config/mnemosyne/public-repos"
H4="$TMP/home4"
make_home "$H4"
mkdir -p "$H4/.claude" "$H4/.config/mnemosyne" "$TMP/pubrepo"
git -C "$TMP/pubrepo" init -q
echo "$TMP/pubrepo" > "$H4/.config/mnemosyne/public-repos"
HOME="$H4" "$H4/Code/shell/mnemosyne/install.sh" --dry-run > "$TMP/home4-dry.out" 2>&1 || fail 'dry run failed in home4'
check 'dry run does not link the hook' test ! -e "$TMP/pubrepo/.git/hooks/pre-push"
check 'dry run says would link the hook' grep -q 'would link .*pre-push' "$TMP/home4-dry.out"
HOME="$H4" "$H4/Code/shell/mnemosyne/install.sh" > "$TMP/home4.out" 2>&1 || fail 'install.sh failed in home4'
check 'pre-push hook linked' test "$(readlink "$TMP/pubrepo/.git/hooks/pre-push")" = "$(cd "$H4/Code/shell/mnemosyne" && pwd -P)/kb/leakcheck/pre-push"
HOME="$H4" "$H4/Code/shell/mnemosyne/install.sh" > "$TMP/home4b.out" 2>&1 || fail 'second install.sh failed in home4'
check 'second run: hook already installed' grep -q 'already installed' "$TMP/home4b.out"

echo '== dangling hook link'
PUB="$TMP/pubrepo"
HK="$PUB/.git/hooks/pre-push"
LI="$H4/Code/shell/mnemosyne/kb/leakcheck/leakcheck-install"
rm -f "$HK"
ln -s "$TMP/moved-away/kb/leakcheck/pre-push" "$HK"
rc=0; HOME="$H4" "$LI" status "$PUB" > "$TMP/status-broken.out" 2>&1 || rc=$?
check 'status reports BROKEN for a dangling link' grep -q 'BROKEN' "$TMP/status-broken.out"
check 'status exits non-zero for a dangling link' test "$rc" -ne 0
rc=0; HOME="$H4" "$LI" install "$PUB" > "$TMP/relink.out" 2>&1 || rc=$?
check 'install relinks a stale link' grep -q 'relinked' "$TMP/relink.out"
check 'relink message shows the old target' grep -qF "was $TMP/moved-away/kb/leakcheck/pre-push" "$TMP/relink.out"
check 'install after a stale link exits 0' test "$rc" -eq 0
check 'relinked hook points at this mnemosyne' test "$(readlink "$HK")" = "$(cd "$H4/Code/shell/mnemosyne" && pwd -P)/kb/leakcheck/pre-push"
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

echo '== unattended reviewer job'
check 'owner install writes the job file' test -f "$H3/Library/LaunchAgents/dev.mnemosyne.kb-learn.plist"
check 'the job runs the stable path, never the clone path' grep -qF "<string>$H3/.config/mnemosyne/home/kb/kb-learn</string>" "$H3/Library/LaunchAgents/dev.mnemosyne.kb-learn.plist"
check 'the job file never names a clone path' bash -c '! grep -qF "$1" "$2"' _ "$ELSEWHERE" "$H3/Library/LaunchAgents/dev.mnemosyne.kb-learn.plist"
check 'a non-owner clone does not touch the job' bash -c '! grep -q "dev.mnemosyne.kb-learn\|mnemosyne-kb-learn" "$1"' _ "$TMP/home3b.out"
check 'a fake HOME never reaches launchctl or systemctl' test ! -s "$FAKE_SCHEDULE_LOG"
HOME="$H3" MNEMOSYNE_CLAUDE_BIN="$TMP/no-such-claude" "$H3/second/install.sh" --dry-run > "$TMP/home3d.out" 2>&1 || fail 'dry run failed in home3'
check 'the owner dry run reports the job as current' grep -q 'dev.mnemosyne.kb-learn.plist is current' "$TMP/home3d.out"
H6="$TMP/home6"
make_home "$H6"
mkdir -p "$H6/.claude"
KB_LEARN_TEST=1 HOME="$H6" "$H6/Code/shell/mnemosyne/install.sh" > "$TMP/home6.out" 2>&1 || fail 'install.sh failed in home6'
check 'with calls allowed the job is bootstrapped' grep -q "^launchctl bootstrap gui/$(id -u) $H6/Library/LaunchAgents/dev.mnemosyne.kb-learn.plist$" "$FAKE_SCHEDULE_LOG"
: > "$FAKE_SCHEDULE_LOG"
KB_LEARN_TEST=1 HOME="$H6" "$H6/Code/shell/mnemosyne/install.sh" > "$TMP/home6b.out" 2>&1 || fail 'second install.sh failed in home6'
check 'a second install does not bootstrap again' bash -c '! grep -q bootstrap "$1"' _ "$FAKE_SCHEDULE_LOG"
cp "$H6/Library/LaunchAgents/dev.mnemosyne.kb-learn.plist" "$TMP/plist.before"
echo 'foreign' > "$H6/Library/LaunchAgents/dev.mnemosyne.kb-learn.plist"
KB_LEARN_TEST=1 HOME="$H6" "$H6/Code/shell/mnemosyne/install.sh" > "$TMP/home6c.out" 2>&1 || fail 'install.sh failed over a foreign job file'
check 'a foreign job file is left alone and the install still succeeds' test "$(cat "$H6/Library/LaunchAgents/dev.mnemosyne.kb-learn.plist")" = foreign
check 'a foreign job file is warned about' grep -q 'not managed by mnemosyne' "$TMP/home6c.out"

# Fake homes for the rename: plugin swap, directory migration, left-behind block.
absent () { [[ ! -e "$1" && ! -L "$1" ]]; }
mode_of () { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }
log_is () { [[ "$(cat "$FAKE_CLAUDE_LOG")" == "$1" ]]; }
run_install () { # home, output file, install.sh args...
  local home="$1" out="$2"; shift 2
  HOME="$home" "$home/Code/shell/mnemosyne/install.sh" "$@" > "$out" 2>&1 || fail "install.sh failed in $home"
}
new_home () { # home: a fake home with a clone and an empty ~/.claude
  make_home "$1"
  mkdir -p "$1/.claude"
}
LIST='plugin marketplace list --json'

echo '== plugin swap'
HS="$TMP/swap1"
new_home "$HS"
AS="$HS/Code/shell/mnemosyne"
export FAKE_CLAUDE_STATE="$TMP/state-swap.json"
echo '[{"name":"agent-home","path":"/old/clone"}]' > "$FAKE_CLAUDE_STATE"
: > "$FAKE_CLAUDE_LOG"
run_install "$HS" "$TMP/swap1.out"
check 'swap: list, remove the old marketplace, add, install, in that order' log_is "$LIST
plugin marketplace remove agent-home
plugin marketplace add $AS --scope user
plugin install mnemosyne@mnemosyne --scope user"
check 'swap: the old marketplace removal is reported' grep -q 'removed the legacy marketplace agent-home' "$TMP/swap1.out"
: > "$FAKE_CLAUDE_LOG"
run_install "$HS" "$TMP/swap2.out"
check 'swap, second run: no remove' bash -c '! grep -q "marketplace remove" "$1"' _ "$FAKE_CLAUDE_LOG"
check 'swap, second run: list, add, install' log_is "$LIST
plugin marketplace add $AS --scope user
plugin install mnemosyne@mnemosyne --scope user"

HS="$TMP/swap2"
new_home "$HS"
echo '[]' > "$FAKE_CLAUDE_STATE"
: > "$FAKE_CLAUDE_LOG"
run_install "$HS" "$TMP/swap3.out"
check 'old marketplace not registered: no remove call' bash -c '! grep -q "marketplace remove" "$1"' _ "$FAKE_CLAUDE_LOG"
check 'old marketplace not registered: add and install run' grep -qx 'plugin install mnemosyne@mnemosyne --scope user' "$FAKE_CLAUDE_LOG"

HS="$TMP/swap3"
new_home "$HS"
echo '[{"name":"agent-home","path":"/old/clone"}]' > "$FAKE_CLAUDE_STATE"
: > "$FAKE_CLAUDE_LOG"
FAKE_CLAUDE_REMOVE_FAIL=1 run_install "$HS" "$TMP/swap4.out"
check 'remove fails: a warning names the marketplace' grep -q 'WARN.*could not remove the legacy marketplace agent-home' "$TMP/swap4.out"
check 'remove fails: add still runs' grep -qx "plugin marketplace add $HS/Code/shell/mnemosyne --scope user" "$FAKE_CLAUDE_LOG"
check 'remove fails: install still runs' grep -qx 'plugin install mnemosyne@mnemosyne --scope user' "$FAKE_CLAUDE_LOG"

echo '== plugin swap keeps the repo settings.json bytes'
HS="$TMP/swap4"
new_home "$HS"
ln -s "$HS/Code/shell/mnemosyne/adapters/claude/settings.json" "$HS/.claude/settings.json"
echo '[{"name":"agent-home","path":"/old/clone"}]' > "$FAKE_CLAUDE_STATE"
: > "$FAKE_CLAUDE_LOG"
run_install "$HS" "$TMP/swap5.out"
check 'settings guard: the fake removed and added through the linked settings' grep -q 'marketplace remove agent-home' "$FAKE_CLAUDE_LOG"
check 'settings guard: the clone settings.json bytes are restored' cmp -s "$ROOT/adapters/claude/settings.json" "$HS/Code/shell/mnemosyne/adapters/claude/settings.json"
unset FAKE_CLAUDE_STATE
: > "$FAKE_CLAUDE_LOG"

echo '== rename migration: fresh machine'
HM="$TMP/mig-fresh"
new_home "$HM"
run_install "$HM" "$TMP/mig-fresh.out"
check 'fresh: no migration line' bash -c '! grep -q "moved .* to " "$1"' _ "$TMP/mig-fresh.out"
check 'fresh: no ~/.config/agent-home' absent "$HM/.config/agent-home"
check 'fresh: no ~/.local/state/agent-home' absent "$HM/.local/state/agent-home"
check 'fresh: no left-behind block' bash -c '! grep -q "left behind by the rename" "$1"' _ "$TMP/mig-fresh.out"
check 'fresh: ends with mnemosyne installed' grep -qx 'mnemosyne installed' "$TMP/mig-fresh.out"

echo '== rename migration: legacy machine'
HM="$TMP/mig-legacy"
new_home "$HM"
CM=$(cd "$HM/Code/shell/mnemosyne" && pwd -P)
mkdir -p "$HM/.config/agent-home" "$HM/.local/state/agent-home/learn"
echo "$CM" > "$HM/.config/agent-home/root"
echo 'keep' > "$HM/.config/agent-home/ha-webhook"
chmod 600 "$HM/.config/agent-home/ha-webhook"
echo 'state' > "$HM/.local/state/agent-home/learn/state.json"
mkdir -p "$HM/.claude/plugins/cache/agent-home"
run_install "$HM" "$TMP/mig-legacy.out"
check 'legacy: the config directory moved' bash -c '[[ -d "$1" && ! -L "$1" ]]' _ "$HM/.config/mnemosyne"
check 'legacy: the old config name is a relative link to mnemosyne' test "$(readlink "$HM/.config/agent-home")" = mnemosyne
check 'legacy: the state directory moved' bash -c '[[ -d "$1" && ! -L "$1" ]]' _ "$HM/.local/state/mnemosyne"
check 'legacy: the old state name is a relative link to mnemosyne' test "$(readlink "$HM/.local/state/agent-home")" = mnemosyne
check 'legacy: a 0600 file keeps 0600' test "$(mode_of "$HM/.config/mnemosyne/ha-webhook")" = 600
check 'legacy: file contents kept' test "$(cat "$HM/.config/mnemosyne/ha-webhook")" = keep
check 'legacy: state contents kept' test "$(cat "$HM/.local/state/mnemosyne/learn/state.json")" = state
check 'legacy: the old name still reads through the link' test "$(cat "$HM/.config/agent-home/ha-webhook")" = keep
check 'legacy: the alias file names the clone' test "$(cat "$HM/.config/mnemosyne/root")" = "$CM"
check 'legacy: moved lines printed' test "$(grep -c 'moved .* to ' "$TMP/mig-legacy.out")" -eq 2
check 'legacy: the left-behind block lists the config link' grep -q "left behind by the rename" "$TMP/mig-legacy.out"
check 'legacy: the block names the old config link' grep -qF "$HM/.config/agent-home -> mnemosyne" "$TMP/mig-legacy.out"
check 'legacy: the block names the old state link' grep -qF "$HM/.local/state/agent-home -> mnemosyne" "$TMP/mig-legacy.out"
check 'legacy: the block names the plugin cache directory' grep -qF "$HM/.claude/plugins/cache/agent-home" "$TMP/mig-legacy.out"
run_install "$HM" "$TMP/mig-legacy2.out"
check 'migrated: a second run moves nothing' bash -c '! grep -q "moved .* to " "$1"' _ "$TMP/mig-legacy2.out"
check 'migrated: the left-behind block still prints' grep -q "left behind by the rename" "$TMP/mig-legacy2.out"
check 'migrated: the links are still there' test "$(readlink "$HM/.config/agent-home")" = mnemosyne

echo '== left-behind block: plugin cache only'
HM="$TMP/mig-cache"
new_home "$HM"
mkdir -p "$HM/.claude/plugins/cache/agent-home"
run_install "$HM" "$TMP/mig-cache.out"
check 'cache only: the block lists the plugin cache' grep -qF "$HM/.claude/plugins/cache/agent-home" "$TMP/mig-cache.out"
check 'cache only: no compatibility link is listed' bash -c '! grep -q "compatibility symlink" "$1"' _ "$TMP/mig-cache.out"

echo '== rename migration: both directories are real'
HM="$TMP/mig-both"
new_home "$HM"
mkdir -p "$HM/.config/agent-home" "$HM/.config/mnemosyne"
echo old > "$HM/.config/agent-home/old-file"
echo new > "$HM/.config/mnemosyne/new-file"
run_install "$HM" "$TMP/mig-both.out"
check 'both: exactly one warning' test "$(grep -c 'WARN.*both .* exist' "$TMP/mig-both.out")" -eq 1
check 'both: the config moved nothing' bash -c '! grep -q "moved .*\.config" "$1"' _ "$TMP/mig-both.out"
check 'both: the old directory is still a real directory with its file' bash -c '[[ -d "$1" && ! -L "$1" && -f "$1/old-file" ]]' _ "$HM/.config/agent-home"
check 'both: the new directory has only its own file' bash -c '[[ -f "$1/new-file" && ! -e "$1/old-file" ]]' _ "$HM/.config/mnemosyne"

echo '== rename migration: dry run on a legacy machine'
HM="$TMP/mig-dry"
new_home "$HM"
CM=$(cd "$HM/Code/shell/mnemosyne" && pwd -P)
mkdir -p "$HM/.config/agent-home" "$HM/.local/state/agent-home/learn" "$TMP/pubrepo-dry"
git -C "$TMP/pubrepo-dry" init -q
echo "$CM" > "$HM/.config/agent-home/root"
echo "$TMP/pubrepo-dry" > "$HM/.config/agent-home/public-repos"
echo '{}' > "$HM/.config/agent-home/leak-check.json"
echo "$TMP/private.git" > "$HM/.config/agent-home/private-url"
before=$(snapshot "$HM")
run_install "$HM" "$TMP/mig-dry.out" --dry-run
after=$(snapshot "$HM")
if [[ "$before" == "$after" ]]; then pass 'dry run: the legacy home is unchanged'; else fail 'dry run: the legacy home changed'; fi
check 'dry run: says would move for both directories' test "$(grep -c 'would move .* and leave a symlink' "$TMP/mig-dry.out")" -eq 2
check 'dry run: nothing was moved' absent "$HM/.config/mnemosyne"
check 'dry run: the legacy public-repos still counts as set up' bash -c '! grep -q "public-repos is missing" "$1"' _ "$TMP/mig-dry.out"
check 'dry run: the legacy leak-check.json still counts as set up' bash -c '! grep -q "leak-check.json is missing" "$1"' _ "$TMP/mig-dry.out"
check 'dry run: the legacy private-url still counts as set up' bash -c '! grep -q "private-url is missing" "$1"' _ "$TMP/mig-dry.out"

echo '== rename migration: a clone owned by another root'
HM="$TMP/mig-other"
new_home "$HM"
OTHER="$TMP/other-clone"
mkdir -p "$OTHER/kb" "$HM/.config/agent-home"
touch "$OTHER/kb/search-kb.sh"
echo "$OTHER" > "$HM/.config/agent-home/root"
echo keep > "$HM/.config/agent-home/note"
run_install "$HM" "$TMP/mig-other.out"
check 'other root: warns that another clone owns the install' grep -q "already installed from $OTHER" "$TMP/mig-other.out"
check 'other root: no migration line' bash -c '! grep -q "moved .* to " "$1"' _ "$TMP/mig-other.out"
check 'other root: the old directory is still a real directory' bash -c '[[ -d "$1" && ! -L "$1" && -f "$1/note" ]]' _ "$HM/.config/agent-home"
check 'other root: no new config directory' absent "$HM/.config/mnemosyne"

echo '== dangling links to a removed clone'
HD="$TMP/dangle"
OLD_DOT=.agent
new_home "$HD"
mkdir -p "$HD/.config/opencode" "$HD/.claude/skills" "$TMP/live-foreign"
AD="$HD/Code/shell/mnemosyne"
ln -s /gone/agent-home/adapters/claude/CLAUDE.md "$HD/.claude/CLAUDE.md"  # legacy agent-home
ln -s /gone/clone/global/persona.md "$HD/.claude/persona.md"
ln -s /gone/other/settings.json "$HD/.claude/settings.json"
ln -s "$TMP/live-foreign" "$HD/.claude/hooks"
echo mine > "$HD/.claude/README.md"
ln -s "/gone/${OLD_DOT}s/old-thing" "$HD/.claude/old-thing"
ln -s /gone/agent-home/skills/old-skill "$HD/.claude/skills/old-skill"  # legacy agent-home
ln -s /gone/other/unrelated "$HD/.claude/skills/unrelated"
ln -s /gone/agent-home/adapters/opencode/AGENTS.md "$HD/.config/opencode/AGENTS.md"  # legacy agent-home
before=$(snapshot "$HD")
run_install "$HD" "$TMP/dangle-dry.out" --dry-run
after=$(snapshot "$HD")
if [[ "$before" == "$after" ]]; then pass 'dangling: dry run changes nothing'; else fail 'dangling: dry run changed the filesystem'; fi
check 'dangling: dry run says would remove the sweep link' grep -qF "would remove dangling legacy link $HD/.claude/old-thing (was -> /gone/${OLD_DOT}s/old-thing)" "$TMP/dangle-dry.out"
check 'dangling: dry run says would remove a skills link' grep -qF "would remove dangling legacy link $HD/.claude/skills/old-skill" "$TMP/dangle-dry.out"
check 'dangling: dry run says would replace a managed link' grep -qF "would replace dangling link $HD/.claude/persona.md (was -> /gone/clone/global/persona.md)" "$TMP/dangle-dry.out"
check 'dangling: dry run says would remove the opencode link' grep -qF "would remove dangling legacy link $HD/.config/opencode/AGENTS.md" "$TMP/dangle-dry.out"

run_install "$HD" "$TMP/dangle-run1.out"
CD=$(cd "$AD" && pwd -P)
expect_link "$HD/.claude/CLAUDE.md" "$CD/adapters/claude/CLAUDE.md"
expect_link "$HD/.claude/persona.md" "$CD/global/persona.md"
expect_link "$HD/.config/opencode/AGENTS.md" "$CD/adapters/opencode/AGENTS.md"
check 'dangling: legacy link at a managed name is removed then relinked' grep -qF "removed dangling legacy link $HD/.claude/CLAUDE.md (was -> /gone/agent-home/adapters/claude/CLAUDE.md)" "$TMP/dangle-run1.out"
check 'dangling: non-legacy link at a managed name is replaced' grep -qF "replaced dangling link $HD/.claude/persona.md (was -> /gone/clone/global/persona.md)" "$TMP/dangle-run1.out"
check 'dangling: legacy link at an unmanaged name is removed' absent "$HD/.claude/old-thing"
check 'dangling: the removal is reported' grep -qF "removed dangling legacy link $HD/.claude/old-thing (was -> /gone/${OLD_DOT}s/old-thing)" "$TMP/dangle-run1.out"
check 'dangling: legacy link in ~/.claude/skills is removed' absent "$HD/.claude/skills/old-skill"
check 'dangling: non-legacy dangling link at an unmanaged name stays' test "$(readlink "$HD/.claude/skills/unrelated")" = /gone/other/unrelated
check 'dangling: non-legacy dangling link at a managed name stays' test "$(readlink "$HD/.claude/settings.json")" = /gone/other/settings.json
check 'dangling: non-legacy dangling link at a managed name warns' grep -qF "settings.json is a symlink to /gone/other/settings.json" "$TMP/dangle-run1.out"
check 'dangling: live foreign link stays' test "$(readlink "$HD/.claude/hooks")" = "$TMP/live-foreign"
check 'dangling: live foreign link warns' grep -qF "hooks is a symlink to $TMP/live-foreign" "$TMP/dangle-run1.out"
check 'dangling: real file stays' test "$(cat "$HD/.claude/README.md")" = mine
check 'dangling: real file warns' grep -qF "README.md exists and is not a symlink" "$TMP/dangle-run1.out"

run_install "$HD" "$TMP/dangle-run2.out"
check 'dangling: second run is silent about dangling links' bash -c '! grep -q "dangling" "$1"' _ "$TMP/dangle-run2.out"

echo '== dangling links: another clone owns the install'
HO="$TMP/dangle-other"
new_home "$HO"
OTHER2="$TMP/other-clone2"
mkdir -p "$OTHER2/kb" "$HO/.config/mnemosyne"
touch "$OTHER2/kb/search-kb.sh"
echo "$OTHER2" > "$HO/.config/mnemosyne/root"
ln -s /gone/agent-home/adapters/claude/CLAUDE.md "$HO/.claude/CLAUDE.md"  # legacy agent-home
ln -s /gone/agent-home/old "$HO/.claude/old-thing"  # legacy agent-home
run_install "$HO" "$TMP/dangle-other.out"
check 'other owner: dangling link at a managed name stays' test "$(readlink "$HO/.claude/CLAUDE.md")" = /gone/agent-home/adapters/claude/CLAUDE.md
check 'other owner: the sweep does not run' test -L "$HO/.claude/old-thing"

echo '== dangling links: link-skills.sh on its own (the Linux per-skill path)'
HK2="$TMP/dangle-skills"
make_home "$HK2"
mkdir -p "$HK2/.claude/skills"
AK="$HK2/Code/shell/mnemosyne"
CK=$(cd "$AK" && pwd -P)
first_skill=""
for skill in "$CK"/skills/*; do
  case "$(basename "$skill")" in .*|*.bak) continue ;; esac
  first_skill=$(basename "$skill")
  break
done
ln -s "/gone/clone/skills/$first_skill" "$HK2/.claude/skills/$first_skill"
before=$(snapshot "$HK2")
HOME="$HK2" "$AK/adapters/claude/link-skills.sh" --dry-run > "$TMP/dangle-skills-dry.out" 2>&1 || fail 'link-skills.sh --dry-run failed'
after=$(snapshot "$HK2")
if [[ "$before" == "$after" ]]; then pass 'link-skills: dry run changes nothing'; else fail 'link-skills: dry run changed the filesystem'; fi
check 'link-skills: dry run says would replace' grep -qF "would replace dangling link $HK2/.claude/skills/$first_skill (was -> /gone/clone/skills/$first_skill)" "$TMP/dangle-skills-dry.out"
HOME="$HK2" "$AK/adapters/claude/link-skills.sh" > "$TMP/dangle-skills.out" 2>&1 || fail 'link-skills.sh failed'
expect_link "$HK2/.claude/skills/$first_skill" "$CK/skills/$first_skill"
check 'link-skills: the replacement is reported' grep -qF "replaced dangling link $HK2/.claude/skills/$first_skill" "$TMP/dangle-skills.out"
HOME="$HK2" "$AK/adapters/claude/link-skills.sh" > "$TMP/dangle-skills2.out" 2>&1 || fail 'link-skills.sh failed again'
check 'link-skills: second run is silent about dangling links' bash -c '! grep -q "dangling" "$1"' _ "$TMP/dangle-skills2.out"

echo '== alias names a removed clone (the field state: the old clone is gone, its alias and links remain)'
dead_home () { # home: legacy config dir with an alias to a removed clone, dangling links into it
  local h="$1"
  new_home "$h"
  mkdir -p "$h/.config/agent-home" "$h/.local/state/agent-home"  # legacy agent-home
  echo "$h/Code/shell/gone-clone" > "$h/.config/agent-home/root"  # legacy agent-home
  echo '{}' > "$h/.config/agent-home/learn.json"  # legacy agent-home
  ln -s "$h/Code/shell/gone-clone/adapters/claude/CLAUDE.md" "$h/.claude/CLAUDE.md"
  ln -s "$h/Code/shell/gone-clone/adapters/claude/hooks" "$h/.claude/hooks"
  mkdir -p "$h/.claude/skills"
  ln -s "$h/Code/shell/gone-clone/skills/foo" "$h/.claude/skills/foo"
}
tree_state () { # home: modes, links and times of every entry, then a checksum of every regular file
  find "$1" -exec ls -ld {} \; | sed "s|$1|HOME|g" | sort
  (cd "$1" && find . -type f | sort | while IFS= read -r f; do cksum < "$f"; echo "$f"; done)
}
HD="$TMP/deadalias"
dead_home "$HD"
CD=$(cd "$HD/Code/shell/mnemosyne" && pwd -P)
WARN_TEXT="the alias file $HD/.config/agent-home/root names $HD/Code/shell/gone-clone, which is not a clone any more: this clone, $CD, changes nothing. To take over the install here: $CD/install.sh --adopt"  # legacy agent-home
ADOPT_TEXT="the alias file names $HD/Code/shell/gone-clone, which is not a clone any more: adopting the install from $CD (the private store of $HD/Code/shell/gone-clone is not moved)"
before=$(tree_state "$HD")
: > "$FAKE_CLAUDE_LOG"; : > "$FAKE_SCHEDULE_LOG"
rc=0; HOME="$HD" "$HD/Code/shell/mnemosyne/install.sh" > "$TMP/deadalias.out" 2>&1 || rc=$?
check 'dead alias: plain install calls no claude command' test ! -s "$FAKE_CLAUDE_LOG"
check 'dead alias: plain install calls no launchctl or systemctl' test ! -s "$FAKE_SCHEDULE_LOG"
check 'dead alias: plain install clones no private store' test ! -e "$HD/Code/shell/mnemosyne/kb/private"
check 'dead alias: plain install exits 0' test "$rc" -eq 0
check 'dead alias: plain install prints the WARN with the --adopt command' grep -qF "$WARN_TEXT" "$TMP/deadalias.out"
check 'dead alias: plain install does not report installed' bash -c '! grep -q "mnemosyne installed" "$1"' _ "$TMP/deadalias.out"
if [[ "$before" == "$(tree_state "$HD")" ]]; then pass 'dead alias: plain install changes nothing'; else fail 'dead alias: plain install changed the home'; fi
check 'dead alias: legacy config dir is still a real directory' bash -c '[[ -d "$1" && ! -L "$1" && ! -e "$2" ]]' _ "$HD/.config/agent-home" "$HD/.config/mnemosyne"  # legacy agent-home

: > "$FAKE_CLAUDE_LOG"; : > "$FAKE_SCHEDULE_LOG"
rc=0; HOME="$HD" "$HD/Code/shell/mnemosyne/install.sh" --dry-run > "$TMP/deadalias-dry.out" 2>&1 || rc=$?
check 'dead alias: plain dry run calls no claude command' test ! -s "$FAKE_CLAUDE_LOG"
check 'dead alias: plain dry run calls no launchctl or systemctl' test ! -s "$FAKE_SCHEDULE_LOG"
check 'dead alias: plain dry run clones no private store' test ! -e "$HD/Code/shell/mnemosyne/kb/private"
check 'dead alias: plain dry run exits 0' test "$rc" -eq 0
check 'dead alias: plain dry run prints the WARN' grep -qF "$WARN_TEXT" "$TMP/deadalias-dry.out"
if [[ "$before" == "$(tree_state "$HD")" ]]; then pass 'dead alias: plain dry run changes nothing'; else fail 'dead alias: plain dry run changed the home'; fi

rc=0; HOME="$HD" "$HD/Code/shell/mnemosyne/install.sh" --adopt --dry-run > "$TMP/deadalias-adry.out" 2>&1 || rc=$?
check 'dead alias: --adopt --dry-run exits 0' test "$rc" -eq 0
check 'dead alias: --adopt --dry-run prints the adopting line' grep -qF "$ADOPT_TEXT" "$TMP/deadalias-adry.out"
if [[ "$before" == "$(tree_state "$HD")" ]]; then pass 'dead alias: --adopt --dry-run changes nothing'; else fail 'dead alias: --adopt --dry-run changed the home'; fi

rc=0; HOME="$HD" "$HD/Code/shell/mnemosyne/install.sh" --adopt > "$TMP/deadalias-adopt.out" 2>&1 || rc=$?
check 'dead alias: --adopt exits 0' test "$rc" -eq 0
check 'dead alias: --adopt prints the adopting line once' test "$(grep -cF "$ADOPT_TEXT" "$TMP/deadalias-adopt.out")" -eq 1
check 'dead alias: --adopt reports installed' grep -q 'mnemosyne installed' "$TMP/deadalias-adopt.out"
check 'dead alias: no already-installed warning' bash -c '! grep -q "already installed from" "$1"' _ "$TMP/deadalias-adopt.out"
check 'dead alias: config dir migrated' test -f "$HD/.config/mnemosyne/learn.json"
check 'dead alias: legacy config name links to the new dir' test "$(readlink "$HD/.config/agent-home")" = mnemosyne  # legacy agent-home
check 'dead alias: state dir migrated' test -d "$HD/.local/state/mnemosyne"
expect_link "$HD/.claude/CLAUDE.md" "$CD/adapters/claude/CLAUDE.md"
expect_link "$HD/.claude/hooks" "$CD/adapters/claude/hooks"
check 'dead alias: the dangling skills link is gone or replaced' bash -c '[[ ! -L "$1" || -e "$1" ]]' _ "$HD/.claude/skills/foo"
check 'dead alias: the alias names the new clone' test "$(cat "$HD/.config/mnemosyne/root")" = "$CD"

echo '== dead alias plus a live other owner found through the ~/.claude links: ignored, links unchanged'
HO="$TMP/deadother"
dead_home "$HO"
make_home "$TMP/deadother-src"
OTHER="$TMP/deadother-src/Code/shell/mnemosyne"
OTHER=$(cd "$OTHER" && pwd -P)
rm -f "$HO/.claude/CLAUDE.md"
ln -s "$OTHER/adapters/claude/CLAUDE.md" "$HO/.claude/CLAUDE.md"
links_of () { find "$1/.claude" -type l -exec ls -ld {} \; | sed "s|$1|HOME|g" | sort; }
before=$(links_of "$HO")
rc=0; HOME="$HO" "$HO/Code/shell/mnemosyne/install.sh" > "$TMP/deadother.out" 2>&1 || rc=$?
check 'dead alias, other owner: plain install exits 0' test "$rc" -eq 0
check 'dead alias, other owner: dead alias is ignored' grep -qF "the alias file names $HO/Code/shell/gone-clone, which is not a clone any more: ignored" "$TMP/deadother.out"
check 'dead alias, other owner: warns of the other owner' grep -qF "already installed from $OTHER" "$TMP/deadother.out"
check 'dead alias, other owner: no adopt text' bash -c '! grep -q "adopting the install" "$1"' _ "$TMP/deadother.out"
expect_link "$HO/.claude/CLAUDE.md" "$OTHER/adapters/claude/CLAUDE.md"
if [[ "$before" == "$(links_of "$HO")" ]]; then pass 'dead alias, other owner: the links are unchanged'; else fail 'dead alias, other owner: the links changed'; fi
check 'dead alias, other owner: the dead-alias links were not swept' test -L "$HO/.claude/hooks" -a -L "$HO/.claude/skills/foo"
check 'dead alias, other owner: the legacy config dir is still a real directory' bash -c '[[ -d "$1" && ! -L "$1" && ! -e "$2" ]]' _ "$HO/.config/agent-home" "$HO/.config/mnemosyne"  # legacy agent-home

echo '== no alias file at all (fresh machine): normal install'
HF="$TMP/freshalias"
new_home "$HF"
rc=0; HOME="$HF" "$HF/Code/shell/mnemosyne/install.sh" > "$TMP/freshalias.out" 2>&1 || rc=$?
check 'fresh home: install exits 0' test "$rc" -eq 0
check 'fresh home: reports installed' grep -q 'mnemosyne installed' "$TMP/freshalias.out"
check 'fresh home: no dead alias text' bash -c '! grep -q "not a clone any more" "$1"' _ "$TMP/freshalias.out"

echo '== alias names a live other clone: unchanged'
HL="$TMP/livealias"
new_home "$HL"
LIVE="$TMP/live-other-clone"
mkdir -p "$LIVE/kb" "$HL/.config/agent-home"  # legacy agent-home
touch "$LIVE/kb/search-kb.sh"
echo "$LIVE" > "$HL/.config/agent-home/root"  # legacy agent-home
run_install "$HL" "$TMP/livealias.out"
check 'live alias: still warns' grep -qF "already installed from $LIVE" "$TMP/livealias.out"
check 'live alias: no takeover of the links' test ! -e "$HL/.claude/CLAUDE.md"

echo '== config dir that cannot be moved'
HC="$TMP/cfgstuck"
new_home "$HC"
mkdir -p "$TMP/cfgstuck-outside" "$HC/.config"
echo '{}' > "$TMP/cfgstuck-outside/learn.json"
ln -s "$TMP/cfgstuck-outside" "$HC/.config/agent-home"  # legacy agent-home
before=$(snapshot "$HC")
dry_rc=0; HOME="$HC" "$HC/Code/shell/mnemosyne/install.sh" --dry-run > "$TMP/cfgstuck-dry.out" 2>&1 || dry_rc=$?
check 'unmovable config: dry run warns' grep -qF 'was not moved to' "$TMP/cfgstuck-dry.out"
check 'unmovable config: dry run exits 0' test "$dry_rc" -eq 0
if [[ "$before" == "$(snapshot "$HC")" ]]; then pass 'unmovable config: dry run writes nothing'; else fail 'unmovable config: dry run wrote something'; fi
rc=0; HOME="$HC" "$HC/Code/shell/mnemosyne/install.sh" > "$TMP/cfgstuck.out" 2>&1 || rc=$?
check 'unmovable config: install exits 1' test "$rc" -eq 1
check 'unmovable config: FAIL line printed' grep -qF '[ FAIL ]' "$TMP/cfgstuck.out"
check 'unmovable config: nothing created at the new config dir' test ! -e "$HC/.config/mnemosyne"
check 'unmovable config: no link made' test ! -e "$HC/.claude/CLAUDE.md"

echo "Passed: $PASS, Failed: $FAIL"
[[ "$FAIL" -eq 0 ]]
