#!/usr/bin/env bash
# mnemosyne must run from any clone path and never assume ~/.agents (legacy ~/.agents). Two parts: a repo-wide scan for a
# hard-coded .agents location, and real installs of copies of this repo into fake homes (the sibling layout
# next to the dotfiles repo, one beside a foreign ~/.agents, and ~/.agents clones as migration sources for --adopt).  # legacy ~/.agents
# Never touches the real HOME.
#
# The scan (tests/relocatable-scan.py) skips only kb/entries, kb/evals/cases, the legacy cutover files and the
# legacy runbook sections. A line may name the previous default location when it carries the marker
# "legacy ~/.agents" and sits in one of the files the scanner names (migration code, its tests and docs); the scan
# prints the count per file and this test pins it. kb/evals keeps its throwaway home, matched by exact spelling
# and counted separately.

set -euo pipefail

export GIT_CONFIG_NOSYSTEM=1
LEGACY_ROOT_VAR=AGENT_HOME  # legacy agent-home
LEGACY_MARKET=agent-home  # legacy agent-home
unset MNEMOSYNE_HOME "$LEGACY_ROOT_VAR" KB_ROOT KB_PRIVATE_DIR KB_ENTRIES_DIR KB_SEARCH
# A leaked KB_LEARN_TEST=1 lifts the gate that keeps a fake HOME away from launchctl and systemctl. The suite sets it
# on purpose, as a canary: in_home and every other installer call must strip it, and the fakes below must stay silent.
export KB_LEARN_TEST=1

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
PASS=0
FAIL=0
# Inside the repo, outside every temp prefix: enforce-delegation exempts temp dirs, so a clone under /tmp
# would make its allow decision prove nothing. Ignored by .gitignore.
BASE=$(cd "$(mktemp -d "$ROOT/.reloc-test.XXXXXX")" && pwd -P)
trap 'rm -rf "$BASE"' EXIT

pass () { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail () { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }
check () { # description, command...
  local desc="$1"; shift
  if "$@" >/dev/null 2>&1; then pass "$desc"; else fail "$desc"; fi
}

echo '== no hard-coded default clone paths'
SCAN_OUT="$BASE/scan.out"
scan_rc=0
git -C "$ROOT" ls-files -co --exclude-standard -z | (cd "$ROOT" && python3 -I tests/relocatable-scan.py) > "$SCAN_OUT" 2> "$BASE/scan.err" || scan_rc=$?
SCAN_COUNT=$(sed -n 's/^scanned \([0-9][0-9]*\) files.*/\1/p' "$SCAN_OUT")
check 'the scanner ran to the end' test "$scan_rc" -eq 0
check 'the scanner reports how many files it read, above the floor' test "${SCAN_COUNT:-0}" -gt 200
SCAN_HITS=$(grep '^HIT ' "$SCAN_OUT" || true)
if [[ -z "$SCAN_HITS" ]]; then pass 'no code or instruction file hard-codes the default clone path'; else fail 'hard-coded default clone path found'; echo "$SCAN_HITS" | head -20; fi
SCAN_MARKERS=$(grep '^MARKERS ' "$SCAN_OUT" || true)
check 'the legacy markers sit only in the pinned files, with the pinned counts (change the pin here on purpose)' test "$SCAN_MARKERS" = "MARKERS AGENTS.md=2 README.md=2 docs/runbooks.md=3 install.sh=3 tests/test-relocatable.sh=26"
echo "  $(tail -n 1 "$SCAN_OUT")"

echo '== the scanner catches every shape of a hard-coded default'
SCAN_DIR="$BASE/scan-fixture"
mkdir -p "$SCAN_DIR/dir with space"
DOT=.agents
scan_fixture () { # relative path, content: the scanner's output for that one file
  printf '%s\n' "$2" > "$SCAN_DIR/$1"
  (cd "$SCAN_DIR" && printf '%s\0' "$1" | python3 -I "$ROOT/tests/relocatable-scan.py")
}
expect_hit () { # relative path, content
  check "scanner flags: ${2//$'\n'/ }" bash -c 'printf "%s" "$1" | grep -q "^HIT "' _ "$(scan_fixture "$1" "$2")"
}
expect_clean () { # relative path, content
  check "scanner allows: ${2//$'\n'/ }" bash -c '! printf "%s" "$1" | grep -q "^HIT "' _ "$(scan_fixture "$1" "$2")"
}
expect_hit 'dir with space/a.sh' "cd \"\$HOME\"/$DOT/kb"
expect_hit 'dir with space/b.sh' "cd \"\$HOME\"/$DOT"
expect_hit 'dir with space/c.sh' "x=\"\${HOME}/$DOT/kb\""
expect_hit 'dir with space/d.sh' "x=\${HOME}/$DOT"
expect_hit 'dir with space/e.sh' "cd ~/$DOT && ls"
expect_hit 'dir with space/f.py' "root = Path.home() / \"$DOT\""
expect_hit 'dir with space/g.py' "root = os.path.join(home, \"$DOT\", \"kb\")"
expect_hit 'dir with space/h.py' "path = cfg_path(\"$DOT\", \"kb\", \"private\")"
expect_hit 'dir with space/i.py' "root = '/srv/$DOT/kb'  # by default"
expect_hit 'dir with space/j.md' "Run \`git -C ~/$DOT status\` by default."
expect_hit 'dir with space/k.md' "$(printf '```bash\nls ~/%s/kb  # by default\n```' "$DOT")"
mkdir -p "$SCAN_DIR/kb/evals/tests"
expect_hit 'kb/evals/p.py' "x = os.environ[\"EVAL_HOME\"]; y = Path.home() / \"$DOT\""
expect_hit 'kb/evals/q.sh' "cd \"\$EVAL_HOME\"; ls ~/$DOT/kb"
expect_clean 'kb/evals/r.py' "run = Path(base) / \"home/$DOT/kb\""
expect_clean 'kb/evals/s.sh' "cd \"\$EVAL_HOME/$DOT/kb/private\""
expect_hit 'dir with space/l.sh' "ls \"\${MNEMOSYNE_HOME:-\$HOME/$DOT}/kb\""
expect_hit 'dir with space/m.md' "The clone is at ~/$DOT by default."
expect_hit 'dir with space/n.md' "The clone is at \`~/$DOT\` by default."
expect_hit 'dir with space/o.md' "Run \`\${MNEMOSYNE_HOME:-~/$DOT}/install.sh\`."
expect_clean 'dir with space/q.sh' "ls \"\${MNEMOSYNE_HOME:-\$HOME/.config/mnemosyne/home}/kb\""
expect_clean 'install.sh' "prev=\"\$HOME/$DOT\"  # legacy ~/$DOT"
expect_clean 'README.md' "Migrate a clone at ~/$DOT. <!-- legacy ~/$DOT -->"
expect_hit 'dir with space/r.sh' "prev=\"\$HOME/$DOT\"  # legacy ~/$DOT"
expect_hit 'dir with space/s.md' "Migrate a clone at ~/$DOT. <!-- legacy ~/$DOT -->"
expect_hit 'dir with space/t.sh' "ROOT=\"\${MNEMOSYNE_HOME:-\$HOME/$DOT}\"  # legacy ~/$DOT"
expect_hit 'dir with space/u.md' "The clone lives at ~/$DOT."
expect_hit 'dir with space/v.md' "The clone (~/$DOT), or another one."
expect_hit 'dir with space/w.md' "Clones: ~/$DOT, ~/Code/x."
expect_hit 'dir with space/x.md' "The clone is at ~/$DOT; it is old."
expect_hit 'dir with space/y.py' "root = os.path.expanduser(\"~\") + \"/$DOT\""
expect_hit 'dir with space/z.py' "root = f\"{home}/$DOT\""
expect_hit 'dir with space/aa.py' "root = os.path.join(home, \"$DOT\")"
expect_hit 'dir with space/bb.py' "root = Path(home).joinpath('$DOT')"
expect_clean 'dir with space/cc.md' "Use ~/$DOT.d only for nothing, or ~/$DOT-old."
expect_hit 'kb/evals/dd.sh' "ls ~/$DOT/kb  # eval throwaway home"
expect_hit 'kb/evals/ee.py' "x = Path.home() / \"$DOT\"  # eval throwaway home"
expect_hit 'kb/evals/tests/ff.sh' "ls ~/$DOT/kb  # eval throwaway home"
expect_clean 'kb/evals/tests/gg.py' "run = self.home / \"$DOT\" / \"kb\"; sh = 'ls ~/$DOT/kb'  # eval throwaway home"
SCAN_CRASH_RC=0
(cd "$SCAN_DIR" && printf 'dir with space\0' | python3 -I "$ROOT/tests/relocatable-scan.py") > /dev/null 2>&1 || SCAN_CRASH_RC=$?
check 'a scanner that crashes exits non-zero (the suite would fail)' test "$SCAN_CRASH_RC" -ne 0

echo '== fake claude'
mkdir -p "$BASE/bin" "$BASE/tmp"
# Registered marketplaces live in a state file per HOME; `list --json` prints them, remove and add update it.
cat > "$BASE/bin/claude" <<'EOF'
#!/usr/bin/env bash
echo "$*" >> "${FAKE_CLAUDE_LOG:?}"
state="$FAKE_CLAUDE_LOG.markets.$(printf %s "$HOME" | cksum | cut -d' ' -f1)"
touch "$state"
case "$*" in
  "plugin marketplace list --json")
    printf '['
    sep=''
    while IFS= read -r name; do
      [[ -n "$name" ]] || continue
      printf '%s{"name":"%s"}' "$sep" "$name"
      sep=','
    done < "$state"
    printf ']\n'
    ;;
  "plugin marketplace remove "*)
    grep -vxF "${4:-}" "$state" > "$state.new" || true
    mv "$state.new" "$state"
    ;;
  "plugin marketplace add "*)
    grep -qxF mnemosyne "$state" || echo mnemosyne >> "$state"
    ;;
esac
exit 0
EOF
chmod +x "$BASE/bin/claude"

# fake launchctl, systemctl and osascript first on PATH: a fake HOME must never reach the real ones
for tool in launchctl systemctl osascript; do
  printf '#!/bin/bash\nprintf "%%s\\n" "%s $*" >> "${FAKE_SCHEDULE_LOG:?}"\n' "$tool" > "$BASE/bin/$tool"
  chmod +x "$BASE/bin/$tool"
done
export PATH="$BASE/bin:$PATH" FAKE_SCHEDULE_LOG="$BASE/schedule-calls.log"
: > "$FAKE_SCHEDULE_LOG"

copy_repo () { # destination
  mkdir -p "$1"
  git -C "$ROOT" ls-files -co --exclude-standard -z | (cd "$ROOT" && cpio -pdm0 "$1" 2>/dev/null)
}
in_home () { # home command...
  local home="$1"; shift
  env -u MNEMOSYNE_HOME -u "$LEGACY_ROOT_VAR" -u KB_LEARN_TEST HOME="$home" MNEMOSYNE_CLAUDE_BIN="$BASE/bin/claude" FAKE_CLAUDE_LOG="$BASE/claude.log" \
    TMPDIR="$BASE/tmp" GIT_TERMINAL_PROMPT=0 "$@"
}
delegation () { # home hook target: prints the hook's output
  local home="$1" target="$3"
  printf '{"tool_name":"Write","tool_input":{"file_path":"%s"}}' "$target" | in_home "$home" "$2"
}

# $1 label, $2 home, $3 clone path, $4 install output file
assert_installed () {
  local label="$1" home="$2" clone="$3" out="$4" real
  real=$(cd "$clone" && pwd -P)
  check "$label: install output says where it installed from" grep -q "installed from $real" "$out"
  check "$label: no WARN about another root" bash -c '! grep -q "already installed from" "$1"' _ "$out"
  check "$label: CLAUDE.md links into the clone" test "$(readlink "$home/.claude/CLAUDE.md")" = "$real/adapters/claude/CLAUDE.md"
  check "$label: hooks link into the clone" test "$(readlink "$home/.claude/hooks")" = "$real/adapters/claude/hooks"
  check "$label: kb links into the clone" test "$(readlink "$home/.claude/kb")" = "$real/kb"
  check "$label: alias file names the clone" test "$(cat "$home/.config/mnemosyne/root")" = "$real"
  check "$label: alias file is mode 644" test "$(ls -l "$home/.config/mnemosyne/root" | cut -c1-10)" = '-rw-r--r--'
  check "$label: the stable symlink points at the clone" test "$(readlink "$home/.config/mnemosyne/home")" = "$real"
  check "$label: the stable symlink leaves no temporary link behind" test -z "$(ls "$home/.config/mnemosyne" | grep 'tmp' || true)"
  check "$label: the plugin marketplace is added from the clone" grep -qxF "plugin marketplace add $real --scope user" "$BASE/claude.log"
  check "$label: the plugin install is attempted" grep -qxF "plugin install mnemosyne@mnemosyne --scope user" "$BASE/claude.log"
  : > "$BASE/claude.log"

  local ctx="$BASE/ctx-$label.out" search="$BASE/search-$label.out" learn="$BASE/learn-$label.out"
  (cd "$home" && in_home "$home" "$home/.claude/hooks/kb-session-context.sh" < /dev/null > "$ctx" 2>&1) || true
  check "$label: the session hook, run through the ~/.claude link, prints the clone as root" test "$(head -n 1 "$ctx")" = "mnemosyne root: $real"
  check "$label: its KB context names search-kb.sh inside the clone" grep -qF "(full: $real/kb/search-kb.sh " "$ctx"
  check "$label: it points nowhere else" bash -c '! grep -qF "$1/kb/" "$2"' _ "$ROOT" "$ctx"
  in_home "$home" "$home/.claude/kb/search-kb.sh" --type feedback --brief > "$search" 2>&1 || true
  check "$label: search-kb.sh through the ~/.claude link finds the clone's entries" grep -q 'never-commit-to-main' "$search"
  check "$label: it wrote its index inside the clone" test -e "$real/kb/index.tsv" -o -e "$real/kb/index.db"
  in_home "$home" "$real/kb/kb-learn" status > "$learn" 2>&1 || true
  check "$label: kb-learn status runs from the clone" grep -q '^proposals_pending: 0' "$learn"
  check "$label: its paths stay in the fake home" bash -c '! grep -qF "$1/kb/" "$2"' _ "$ROOT" "$learn"
  local out_allow out_deny
  out_allow=$(delegation "$home" "$home/.claude/hooks/enforce-delegation.sh" "$real/kb/entries/rules/x.md")
  check "$label: enforce-delegation allows an edit under the clone" test -z "$out_allow"
  out_deny=$(delegation "$home" "$home/.claude/hooks/enforce-delegation.sh" "$BASE/outside/x.md")
  check "$label: enforce-delegation denies an edit outside it" bash -c 'printf "%s" "$1" | grep -q "\"deny\""' _ "$out_deny"
}

echo '== a clone at its own path, beside a foreign ~/.agents'  # legacy ~/.agents
H1="$BASE/work-laptop"
CLONE1="$H1/Code/shell/mnemosyne"
mkdir -p "$H1/.agents/notes" "$H1/.claude" "$H1/.config"  # legacy ~/.agents
printf 'unrelated work file\n' > "$H1/.agents/FOREIGN.md"  # legacy ~/.agents
printf 'x\n' > "$H1/.agents/notes/n.txt"  # legacy ~/.agents
copy_repo "$CLONE1"
foreign_state () { (cd "$H1" && find .agents | sort && find .agents -type f -exec cksum {} + | sort); }
FOREIGN_BEFORE=$(foreign_state)
: > "$BASE/claude.log"
in_home "$H1" "$CLONE1/install.sh" > "$BASE/install-1.out" 2>&1 || fail 'install.sh failed for the clone at its own path'
assert_installed 'own path' "$H1" "$CLONE1" "$BASE/install-1.out"
check 'own path: the foreign ~/.agents is byte-identical and has no new file' test "$FOREIGN_BEFORE" = "$(foreign_state)"  # legacy ~/.agents
check 'own path: a foreign ~/.agents file is not exempt from delegation' bash -c 'printf "%s" "$1" | grep -q "\"deny\""' _ "$(delegation "$H1" "$H1/.claude/hooks/enforce-delegation.sh" "$H1/.agents/FOREIGN.md")"  # legacy ~/.agents
in_home "$H1" "$CLONE1/install.sh" > "$BASE/install-1b.out" 2>&1 || fail 'second install.sh failed for the clone at its own path'
check 'own path: a second install is idempotent' grep -q 'mnemosyne installed' "$BASE/install-1b.out"

echo '== MNEMOSYNE_HOME precedence'
DECOY="$BASE/decoy"
mkdir -p "$DECOY/kb" "$BASE/not-a-clone"
: > "$DECOY/kb/search-kb.sh"
REAL1=$(cd "$CLONE1" && pwd -P)
HOOK1="$H1/.claude/hooks/kb-session-context.sh"
first_line () { (cd "$H1" && env HOME="$H1" TMPDIR="$BASE/tmp" "$@" "$HOOK1" < /dev/null 2>&1 | head -n 1); }
check 'a valid MNEMOSYNE_HOME wins over the script location' test "$(first_line MNEMOSYNE_HOME="$DECOY")" = "mnemosyne root: $DECOY"
check 'an MNEMOSYNE_HOME that is not a clone is ignored' test "$(first_line MNEMOSYNE_HOME="$BASE/not-a-clone")" = "mnemosyne root: $REAL1"
check 'a legacy AGENT_HOME that is a clone is still honoured' test "$(first_line "$LEGACY_ROOT_VAR=$DECOY")" = "mnemosyne root: $DECOY"  # legacy agent-home
check 'MNEMOSYNE_HOME wins over a legacy AGENT_HOME' test "$(first_line MNEMOSYNE_HOME="$DECOY" "$LEGACY_ROOT_VAR=$BASE/not-a-clone")" = "mnemosyne root: $DECOY"  # legacy agent-home
check 'a non-clone MNEMOSYNE_HOME falls back to a legacy AGENT_HOME clone' test "$(first_line MNEMOSYNE_HOME="$BASE/not-a-clone" "$LEGACY_ROOT_VAR=$DECOY")" = "mnemosyne root: $DECOY"  # legacy agent-home
ENVFILE="$BASE/claude-env"; : > "$ENVFILE"
(cd "$H1" && in_home "$H1" env CLAUDE_ENV_FILE="$ENVFILE" "$HOOK1" < /dev/null > /dev/null 2>&1) || true
check 'the session hook exports MNEMOSYNE_HOME through CLAUDE_ENV_FILE' test "$(bash -c '. "$1"; printf %s "$MNEMOSYNE_HOME"' _ "$ENVFILE")" = "$REAL1"
check 'the session hook still exports the legacy AGENT_HOME through CLAUDE_ENV_FILE' test "$(bash -c '. "$1"; printf %s "$AGENT_HOME"' _ "$ENVFILE")" = "$REAL1"  # legacy agent-home

echo '== a decoy MNEMOSYNE_HOME in the environment does not steer the installer'
H3="$BASE/decoy-home"
CLONE3="$H3/clone"
mkdir -p "$H3/.claude"
copy_repo "$CLONE3"
: > "$BASE/claude.log"
env -u KB_LEARN_TEST HOME="$H3" MNEMOSYNE_HOME="$DECOY" MNEMOSYNE_CLAUDE_BIN="$BASE/bin/claude" FAKE_CLAUDE_LOG="$BASE/claude.log" TMPDIR="$BASE/tmp" "$CLONE3/install.sh" > "$BASE/install-3.out" 2>&1 || fail 'install.sh failed with a decoy MNEMOSYNE_HOME'
REAL3=$(cd "$CLONE3" && pwd -P)
check 'decoy: links point into the clone it ran from' test "$(readlink "$H3/.claude/kb")" = "$REAL3/kb"
check 'decoy: the alias names the clone it ran from' test "$(cat "$H3/.config/mnemosyne/root")" = "$REAL3"
H3L="$BASE/decoy-home-legacy"
CLONE3L="$H3L/clone"
mkdir -p "$H3L/.claude"
copy_repo "$CLONE3L"
env -u KB_LEARN_TEST HOME="$H3L" "$LEGACY_ROOT_VAR=$DECOY" MNEMOSYNE_CLAUDE_BIN="$BASE/bin/claude" FAKE_CLAUDE_LOG="$BASE/claude.log" TMPDIR="$BASE/tmp" "$CLONE3L/install.sh" > "$BASE/install-3l.out" 2>&1 || fail 'install.sh failed with a decoy AGENT_HOME'  # legacy agent-home
REAL3L=$(cd "$CLONE3L" && pwd -P)
check 'decoy, legacy AGENT_HOME: links point into the clone it ran from' test "$(readlink "$H3L/.claude/kb")" = "$REAL3L/kb"  # legacy agent-home
check 'decoy, legacy AGENT_HOME: the alias names the clone it ran from' test "$(cat "$H3L/.config/mnemosyne/root")" = "$REAL3L"  # legacy agent-home

echo '== the default layout (a clone next to the dotfiles repo)'
H2="$BASE/mac"
mkdir -p "$H2/.claude"
copy_repo "$H2/Code/shell/mnemosyne"
: > "$BASE/claude.log"
in_home "$H2" "$H2/Code/shell/mnemosyne/install.sh" > "$BASE/install-2.out" 2>&1 || fail 'install.sh failed for the default layout'
assert_installed 'default layout' "$H2" "$H2/Code/shell/mnemosyne" "$BASE/install-2.out"
check 'default layout: nothing is created at the legacy location' test ! -e "$H2/.agents" -a ! -L "$H2/.agents"  # legacy ~/.agents

echo '== a second clone does not take over an install that has no alias file'
H5="$BASE/hijack"
mkdir -p "$H5/.claude"
copy_repo "$H5/.agents"  # legacy ~/.agents
copy_repo "$H5/Code/ah2"
REAL5A=$(cd "$H5/.agents" && pwd -P)  # legacy ~/.agents
REAL5B=$(cd "$H5/Code/ah2" && pwd -P)
in_home "$H5" "$REAL5A/install.sh" > "$BASE/h5-first.out" 2>&1 || fail 'install.sh failed for the default clone in the hijack home'
rm -f "$H5/.config/mnemosyne/root"
: > "$BASE/claude.log"
STABLE5="$H5/.config/mnemosyne/home"
in_home "$H5" "$REAL5B/install.sh" > "$BASE/h5-second.out" 2>&1 || fail 'install.sh failed for the second clone in the hijack home'
check 'hijack: the second clone warns that another root is installed, naming both roots' grep -q "already installed from $REAL5A.*this clone, $REAL5B," "$BASE/h5-second.out"
check 'hijack: exactly one WARN line' test "$(grep -c WARN "$BASE/h5-second.out")" -eq 1
check 'hijack: the warning names the command that switches' grep -qF "$REAL5B/install.sh --adopt" "$BASE/h5-second.out"
check 'hijack: no alias file is written' test ! -e "$H5/.config/mnemosyne/root"
check 'hijack: the stable symlink stays on the first clone' test "$(readlink "$STABLE5")" = "$REAL5A"
check 'hijack: no plugin command runs' test ! -s "$BASE/claude.log"
check 'hijack: the links stay on the first clone' test "$(readlink "$H5/.claude/CLAUDE.md")" = "$REAL5A/adapters/claude/CLAUDE.md"
check 'hijack: the kb link stays on the first clone' test "$(readlink "$H5/.claude/kb")" = "$REAL5A/kb"
in_home "$H5" "$REAL5A/install.sh" > "$BASE/h5-third.out" 2>&1 || fail 'install.sh failed when rerun from the first clone'
check 'hijack: the first clone restores the missing alias file' test "$(cat "$H5/.config/mnemosyne/root")" = "$REAL5A"
rm -f "$STABLE5"
in_home "$H5" "$REAL5A/install.sh" > "$BASE/h5-third-b.out" 2>&1 || fail 'install.sh failed when rerun to restore the stable symlink'
check 'hijack: the first clone restores a missing stable symlink' test "$(readlink "$STABLE5")" = "$REAL5A"
check 'hijack: the first clone registers the plugin again' grep -qxF "plugin marketplace add $REAL5A --scope user" "$BASE/claude.log"
: > "$BASE/claude.log"
# The fake HOME gate writes the job files and loads nothing. Which files depends on the fake launchctl: the plist.
PLIST5="$H5/Library/LaunchAgents/dev.mnemosyne.kb-learn.plist"
rm -f "$PLIST5"
in_home "$H5" "$REAL5B/install.sh" --adopt > "$BASE/h5-adopt.out" 2>&1 || fail 'install.sh --adopt failed'
check 'adopt: the alias file names the adopting clone' test "$(cat "$H5/.config/mnemosyne/root")" = "$REAL5B"
check 'adopt: the links move to the adopting clone' test "$(readlink "$H5/.claude/CLAUDE.md")" = "$REAL5B/adapters/claude/CLAUDE.md"
check 'adopt: the kb link moves too' test "$(readlink "$H5/.claude/kb")" = "$REAL5B/kb"
check 'adopt: the stable symlink moves to the adopting clone' test "$(readlink "$STABLE5")" = "$REAL5B"
check 'adopt: a missing reviewer job file is written' grep -qxF '<!-- managed by mnemosyne -->' "$PLIST5"
check 'adopt: the job runs the stable path' grep -qF "<string>$H5/.config/mnemosyne/home/kb/kb-learn</string>" "$PLIST5"
check 'adopt: the old clone gets no stray entry from the link swap' test -z "$(find "$REAL5A" -maxdepth 1 -name 'home*' ! -name 'home' -o -maxdepth 1 -name 'home' | head -n 1)"
check 'adopt: the old clone holds no temporary link' test -z "$(find "$REAL5A" -name '*.tmp.*' | head -n 1)"
check 'adopt: the plugin is added from the adopting clone' grep -qxF "plugin marketplace add $REAL5B --scope user" "$BASE/claude.log"
check 'adopt: the marketplace registered from the previous clone is removed' grep -qxF "plugin marketplace remove mnemosyne" "$BASE/claude.log"
check 'adopt: the removal comes before the add' test "$(grep -nxF 'plugin marketplace remove mnemosyne' "$BASE/claude.log" | head -n 1 | cut -d: -f1)" -lt "$(grep -nxF "plugin marketplace add $REAL5B --scope user" "$BASE/claude.log" | head -n 1 | cut -d: -f1)"
check 'adopt: the marketplace list is asked first' test "$(head -n 1 "$BASE/claude.log")" = 'plugin marketplace list --json'
check 'adopt: no WARN about another root' bash -c '! grep -q "already installed from .* leaves" "$1"' _ "$BASE/h5-adopt.out"
cp "$PLIST5" "$BASE/h5-plist.before"
in_home "$H5" "$REAL5A/install.sh" --adopt > "$BASE/h5-adopt-current.out" 2>&1 || fail 'install.sh --adopt failed with current job files'
check 'adopt, current job file: byte-identical' cmp -s "$BASE/h5-plist.before" "$PLIST5"
check 'adopt, current job file: the output says unchanged' grep -qF "$PLIST5: unchanged" "$BASE/h5-adopt-current.out"
printf 'foreign\n' > "$PLIST5"
cp "$PLIST5" "$BASE/h5-plist.foreign"
FOREIGN_RC=0
in_home "$H5" "$REAL5B/install.sh" --adopt > "$BASE/h5-adopt-foreign.out" 2>&1 || FOREIGN_RC=$?
check 'adopt, foreign job file: the install succeeds' test "$FOREIGN_RC" -eq 0
check 'adopt, foreign job file: byte-identical' cmp -s "$BASE/h5-plist.foreign" "$PLIST5"
check 'adopt, foreign job file: warned about' grep -qF "$PLIST5 exists and is not managed by mnemosyne" "$BASE/h5-adopt-foreign.out"

echo '== a registered legacy marketplace is removed before the add'
HL="$BASE/legacy-market"
mkdir -p "$HL/.claude"
copy_repo "$HL/Code/mn"
REALL=$(cd "$HL/Code/mn" && pwd -P)
MARKETS_L="$BASE/claude.log.markets.$(printf %s "$HL" | cksum | cut -d' ' -f1)"
printf '%s\n' "$LEGACY_MARKET" > "$MARKETS_L"
: > "$BASE/claude.log"
in_home "$HL" "$REALL/install.sh" > "$BASE/hl.out" 2>&1 || fail 'install.sh failed with a legacy marketplace registered'
check 'legacy marketplace: it is removed' grep -qxF "plugin marketplace remove $LEGACY_MARKET" "$BASE/claude.log"  # legacy agent-home
check 'legacy marketplace: the removal comes before the add' test "$(grep -nxF "plugin marketplace remove $LEGACY_MARKET" "$BASE/claude.log" | head -n 1 | cut -d: -f1)" -lt "$(grep -nxF "plugin marketplace add $REALL --scope user" "$BASE/claude.log" | head -n 1 | cut -d: -f1)"  # legacy agent-home
check 'legacy marketplace: the new plugin is installed after it' grep -qxF "plugin install mnemosyne@mnemosyne --scope user" "$BASE/claude.log"
check 'legacy marketplace: only mnemosyne stays registered' test "$(cat "$MARKETS_L")" = 'mnemosyne'
: > "$BASE/claude.log"
in_home "$HL" "$REALL/install.sh" > "$BASE/hl2.out" 2>&1 || fail 'second install.sh failed with the legacy marketplace gone'
check 'legacy marketplace, rerun: nothing is removed' bash -c '! grep -q "marketplace remove" "$1"' _ "$BASE/claude.log"

echo '== no alias file: the links in ~/.claude name the owner'
H9="$BASE/links-owner"
mkdir -p "$H9/.claude"
copy_repo "$H9/Code/a"
copy_repo "$H9/Code/b"
REAL9A=$(cd "$H9/Code/a" && pwd -P)
REAL9B=$(cd "$H9/Code/b" && pwd -P)
in_home "$H9" "$REAL9A/install.sh" > "$BASE/h9-first.out" 2>&1 || fail 'install.sh failed for the first clone in the links-owner home'
rm -f "$H9/.config/mnemosyne/root"
: > "$BASE/claude.log"
in_home "$H9" "$REAL9B/install.sh" > "$BASE/h9-second.out" 2>&1 || fail 'install.sh failed for the second clone in the links-owner home'
check 'links owner: the second clone warns and names the clone the links point into' grep -q "already installed from $REAL9A (the links in" "$BASE/h9-second.out"
check 'links owner: exactly one WARN line' test "$(grep -c WARN "$BASE/h9-second.out")" -eq 1
check 'links owner: no alias file is written' test ! -e "$H9/.config/mnemosyne/root"
check 'links owner: the stable symlink stays on the first clone' test "$(readlink "$H9/.config/mnemosyne/home")" = "$REAL9A"
check 'links owner: no plugin command runs' test ! -s "$BASE/claude.log"
check 'links owner: the links stay' test "$(readlink "$H9/.claude/kb")" = "$REAL9A/kb"
in_home "$H9" "$REAL9A/install.sh" > "$BASE/h9-third.out" 2>&1 || fail 'install.sh failed when rerun from the owning clone'
check 'links owner: the owning clone restores the alias file' test "$(cat "$H9/.config/mnemosyne/root")" = "$REAL9A"

echo '== a clone at the default location that was never installed still owns the machine'
H6="$BASE/never-installed"
mkdir -p "$H6/.claude"
copy_repo "$H6/.agents"  # legacy ~/.agents
copy_repo "$H6/Code/ah2"
REAL6A=$(cd "$H6/.agents" && pwd -P)  # legacy ~/.agents
: > "$BASE/claude.log"
in_home "$H6" "$H6/Code/ah2/install.sh" > "$BASE/h6.out" 2>&1 || fail 'install.sh failed for the second clone in the never-installed home'
check 'never installed: the second clone warns and names the clone at the default location' grep -q "already installed from $REAL6A (the clone at" "$BASE/h6.out"
check 'never installed: no alias file is written' test ! -e "$H6/.config/mnemosyne/root"
check 'never installed: no link is created' test ! -e "$H6/.claude/CLAUDE.md" -a ! -e "$H6/.claude/kb"
check 'never installed: no plugin command runs' test ! -s "$BASE/claude.log"

echo '== a clone path with a control character is refused'
H8="$BASE/newline-home"
mkdir -p "$H8/.claude"
NLCLONE="$BASE/new
line/clone"
copy_repo "$NLCLONE"
nl_rc=0
in_home "$H8" "$NLCLONE/install.sh" > "$BASE/h8.out" 2>&1 || nl_rc=$?
check 'newline in the root: install.sh exits 2' test "$nl_rc" -eq 2
check 'newline in the root: it says why' grep -q 'control character' "$BASE/h8.out"
check 'newline in the root: nothing is written' test ! -e "$H8/.config" -a -z "$(ls -A "$H8/.claude")"

echo '== the CLAUDE_ENV_FILE export reads back under every shell'
WEIRD="$BASE/we ird'q \$d \$(touch $BASE/PWNED) \"x\""
mkdir -p "$WEIRD/kb"
: > "$WEIRD/kb/search-kb.sh"
WENV="$BASE/weird-env"; : > "$WENV"
(cd "$H1" && in_home "$H1" env MNEMOSYNE_HOME="$WEIRD" CLAUDE_ENV_FILE="$WENV" "$HOOK1" < /dev/null > /dev/null 2>&1) || true
for shell_name in bash sh dash zsh /bin/bash; do
  command -v "$shell_name" > /dev/null 2>&1 || continue
  check "the export reads back under $shell_name" test "$("$shell_name" -c '. "$1"; printf %s "$MNEMOSYNE_HOME"' _ "$WENV")" = "$WEIRD"
done
check 'sourcing the export runs no command from the path' test ! -e "$BASE/PWNED"

echo '== enforce-delegation: only validated roots are exempt'
HOOK_H1="$H1/.claude/hooks/enforce-delegation.sh"
hook_denies () { # label, target, env assignments...
  local label="$1" target="$2"; shift 2
  check "$label" bash -c 'printf "%s" "$1" | grep -q "\"deny\""' _ "$(delegation_env "$H1" "$HOOK_H1" "$target" "$@")"
}
hook_allows () { # label, target, env assignments...
  local label="$1" target="$2"; shift 2
  check "$label" test -z "$(delegation_env "$H1" "$HOOK_H1" "$target" "$@")"
}
delegation_env () { # home hook target env assignments...
  local home="$1" hook="$2" target="$3"; shift 3
  printf '{"tool_name":"Write","tool_input":{"file_path":"%s"}}' "$target" | (cd "${HOOK_CWD:-.}" && in_home "$home" env "$@" "$hook")
}
OUTSIDE="$BASE/outside/x.md"
mkdir -p "$BASE/outside"
mkdir -p "$BASE/kb"; : > "$BASE/kb/search-kb.sh"
mkdir -p "$H1/kb"; : > "$H1/kb/search-kb.sh"
mkdir -p "$BASE/relcwd/relclone/kb"; : > "$BASE/relcwd/relclone/kb/search-kb.sh"
hook_denies 'MNEMOSYNE_HOME=/ exempts nothing' "$OUTSIDE" MNEMOSYNE_HOME=/
hook_denies 'MNEMOSYNE_HOME=/ does not exempt a project under HOME' "$H1/Code/app/Main.kt" MNEMOSYNE_HOME=/
hook_denies 'MNEMOSYNE_HOME as a parent of HOME exempts nothing' "$OUTSIDE" MNEMOSYNE_HOME="$BASE"
hook_denies 'MNEMOSYNE_HOME equal to HOME exempts nothing' "$H1/Code/app/Main.kt" MNEMOSYNE_HOME="$H1"
hook_denies 'an empty MNEMOSYNE_HOME exempts nothing' "$OUTSIDE" MNEMOSYNE_HOME=
HOOK_CWD="$BASE/relcwd" hook_denies 'a relative MNEMOSYNE_HOME exempts nothing' "$BASE/relcwd/relclone/x.md" MNEMOSYNE_HOME=relclone
hook_allows 'an empty MNEMOSYNE_HOME falls back to the script-relative clone' "$REAL1/kb/entries/rules/x.md" MNEMOSYNE_HOME=
hook_allows 'a valid MNEMOSYNE_HOME is exempt' "$DECOY/x.md" MNEMOSYNE_HOME="$DECOY"
hook_allows 'the script-relative clone stays exempt next to a valid MNEMOSYNE_HOME' "$REAL1/kb/entries/rules/x.md" MNEMOSYNE_HOME="$DECOY"
hook_allows 'a legacy AGENT_HOME that is a clone is still exempt' "$DECOY/x.md" "$LEGACY_ROOT_VAR=$DECOY"  # legacy agent-home
hook_denies 'a legacy AGENT_HOME=/ exempts nothing' "$OUTSIDE" "$LEGACY_ROOT_VAR=/"  # legacy agent-home

echo '== enforce-delegation: literal and symlink-free spellings'
LINK1="$BASE/link-to-clone"; ln -s "$REAL1" "$LINK1"
DECOY2="$BASE/decoy2"; mkdir -p "$DECOY2/kb"; : > "$DECOY2/kb/search-kb.sh"
LINK2="$BASE/link-to-decoy2"; ln -s "$DECOY2" "$LINK2"
hook_allows 'a Write into a new subdirectory of the clone' "$REAL1/kb/entries/projects/brand-new/x.md"
hook_allows 'a Write into a new subdirectory through a symlink to the clone' "$LINK1/kb/entries/projects/brand-new/x.md"
hook_allows 'a symlinked MNEMOSYNE_HOME: the symlink spelling, new subdirectory' "$LINK2/new/dir/x.md" MNEMOSYNE_HOME="$LINK2"
hook_allows 'a symlinked MNEMOSYNE_HOME: the physical spelling, new subdirectory' "$DECOY2/new/dir/x.md" MNEMOSYNE_HOME="$LINK2"
hook_denies 'a symlinked MNEMOSYNE_HOME does not exempt its neighbours' "$BASE/outside/new/x.md" MNEMOSYNE_HOME="$LINK2"
H7="$BASE/stable-link"
mkdir -p "$H7/.claude" "$H7/.config/mnemosyne"
ln -s "$REAL1" "$H7/.config/mnemosyne/home"
check 'the stable symlink to the clone: a Write into a new subdirectory is exempt' test -z "$(delegation_env "$H7" "$HOOK_H1" "$H7/.config/mnemosyne/home/kb/entries/projects/brand-new/x.md")"
check 'that symlink does not exempt a sibling directory' bash -c 'printf "%s" "$1" | grep -q "\"deny\""' _ "$(delegation_env "$H7" "$HOOK_H1" "$H7/elsewhere/x.md")"
H7B="$BASE/stable-link-elsewhere"
mkdir -p "$H7B/.claude" "$H7B/.config/mnemosyne" "$BASE/not-the-clone/kb"
ln -s "$BASE/not-the-clone" "$H7B/.config/mnemosyne/home"
check 'a stable symlink to a directory that is not the clone exempts nothing' bash -c 'printf "%s" "$1" | grep -q "\"deny\""' _ "$(delegation_env "$H7B" "$HOOK_H1" "$H7B/.config/mnemosyne/home/kb/new/x.md")"
check 'a plain foreign directory named .agents in HOME is not exempt' bash -c 'printf "%s" "$1" | grep -q "\"deny\""' _ "$(delegation_env "$H1" "$HOOK_H1" "$H1/.agents/notes/new/x.md")"  # legacy ~/.agents

echo '== enforce-delegation: a path with a ".." segment is judged by where it lands'
mkdir -p "$H1/Code/shell/other-repo" "$H1/Code/proj" "$H1/proj/src" "$H1/proj/.claude" "$H1/.claude"
hook_denies 'clone/../other-repo/y.kt is denied (a root prefix before ".." proves nothing)' "$REAL1/../other-repo/y.kt"
check 'the stable symlink spelled with ".." out of the clone is denied (stable/../../../Code/proj/y.kt)' bash -c 'printf "%s" "$1" | grep -q "\"deny\""' _ "$(delegation_env "$H7" "$HOOK_H1" "$H7/.config/mnemosyne/home/../../../Code/proj/y.kt")"
hook_denies 'a symlinked MNEMOSYNE_HOME spelled with ".." out of the root is denied' "$LINK2/../outside/x.md" MNEMOSYNE_HOME="$LINK2"
hook_denies 'a ".." that escapes TMPDIR is not exempt by the temp-dir prefix' "$BASE/tmp/../outside/x.md"
hook_denies 'a ".." that escapes /tmp is not exempt by the temp-dir prefix' "/tmp/../etc/y.kt"
hook_denies 'a ".." that escapes a .claude directory is not exempt' "$H1/proj/.claude/../src/x.kt"
hook_denies 'a ".." through a directory that does not exist is denied' "$REAL1/kb/missing/../x.md"
hook_denies 'a path that ends in ".." is denied' "$REAL1/kb/.."
hook_allows 'a ".." that stays inside the clone is allowed' "$REAL1/kb/entries/../entries/rules/x.md"
check 'the stable symlink spelled with ".." that stays inside the clone is allowed' test -z "$(delegation_env "$H7" "$HOOK_H1" "$H7/.config/mnemosyne/home/kb/../kb/entries/x.md")"
hook_allows 'a symlinked MNEMOSYNE_HOME spelled with ".." back into the root is allowed' "$LINK2/../decoy2/x.md" MNEMOSYNE_HOME="$LINK2"
hook_allows 'a ".." inside .claude is allowed' "$H1/.claude/hooks/../agents/x.md"
hook_allows 'a ".." inside the temp dir is allowed' "$BASE/tmp/../tmp/x.md"

echo '== the stable symlink: refusals and dry run'
H10="$BASE/stable-refuse"
mkdir -p "$H10/.claude" "$H10/.config/mnemosyne"
copy_repo "$H10/Code/shell/mnemosyne"
printf 'not a link\n' > "$H10/.config/mnemosyne/home"
in_home "$H10" "$H10/Code/shell/mnemosyne/install.sh" > "$BASE/h10.out" 2>&1 || fail 'install.sh failed with a regular file at the stable path'
check 'refuse: a regular file at the stable path is left untouched' test "$(cat "$H10/.config/mnemosyne/home")" = 'not a link'
check 'refuse: the install says it did not rewrite it' grep -q "home exists and is not a symlink: not rewritten" "$BASE/h10.out"
H11="$BASE/stable-dry"
mkdir -p "$H11/.claude"
copy_repo "$H11/Code/shell/mnemosyne"
in_home "$H11" "$H11/Code/shell/mnemosyne/install.sh" --dry-run > "$BASE/h11.out" 2>&1 || fail 'install.sh --dry-run failed'
check 'dry run: no stable symlink is written' test ! -L "$H11/.config/mnemosyne/home"
check 'dry run: it says it would link it' grep -q "would link .*mnemosyne/home -> " "$BASE/h11.out"


echo '== --adopt moves the previous private store'
export GIT_CONFIG_GLOBAL=/dev/null
make_private () { # directory: a private store with one commit, one edited tracked file and one untracked file
  mkdir -p "$1/rules"
  git -C "$1" init -q
  printf 'first\n' > "$1/rules/a.md"
  git -C "$1" add rules/a.md
  git -C "$1" -c user.name=t -c user.email=t@t commit -q -m one
  printf 'edited, not committed\n' >> "$1/rules/a.md"
  printf 'untracked\n' > "$1/rules/b.md"
}
store_state () { # directory: file listing with checksums, git status and head
  (cd "$1" && find . -path ./.git -prune -o -type f -exec cksum {} + | sort && git status --porcelain && git rev-parse HEAD)
}
make_remote () { # directory: a bare repo with one commit, the private-url a fresh clone would use
  git init -q --bare "$1"
  mkdir -p "$1.work"
  git -C "$1.work" init -q
  printf 'remote\n' > "$1.work/r.md"
  git -C "$1.work" add r.md
  git -C "$1.work" -c user.name=t -c user.email=t@t commit -q -m remote
  git -C "$1.work" push -q "$1" HEAD
}
REMOTE="$BASE/private-remote.git"
make_remote "$REMOTE"
set_private_url () { # home
  mkdir -p "$1/.config/mnemosyne"
  printf '%s\n' "$REMOTE" > "$1/.config/mnemosyne/private-url"
}
# Builds home $1 with an old clone at the legacy location, installed, and a new clone beside it.
adopt_home () { # name
  local home="$BASE/adopt-$1"
  mkdir -p "$home/.claude"
  copy_repo "$home/.agents"  # legacy ~/.agents
  copy_repo "$home/Code/shell/mnemosyne"
  printf '%s' "$home"
}
adopt_run () { # home extra-env... : adopt the new clone, output in $BASE/adopt.out, status in ADOPT_RC
  local home="$1"; shift
  ADOPT_RC=0
  in_home "$home" env "$@" "$home/Code/shell/mnemosyne/install.sh" --adopt > "$BASE/adopt.out" 2>&1 || ADOPT_RC=$?
}

# present, dirty
HA=$(adopt_home present)
OLDA=$(cd "$HA/.agents" && pwd -P)  # legacy ~/.agents
NEWA=$(cd "$HA/Code/shell/mnemosyne" && pwd -P)
make_private "$OLDA/kb/private"
set_private_url "$HA"
in_home "$HA" "$OLDA/install.sh" > "$BASE/adopt-first.out" 2>&1 || fail 'install.sh failed for the old clone'
BEFORE=$(store_state "$OLDA/kb/private")
adopt_run "$HA" X=1
check 'migration: --adopt succeeds' test "$ADOPT_RC" -eq 0
check 'migration: the private store is in the new clone, byte for byte, with the same git status and head' test "$BEFORE" = "$(store_state "$NEWA/kb/private")"
check 'migration: the uncommitted edit and the untracked file arrived' test -f "$NEWA/kb/private/rules/b.md" -a "$(wc -l < "$NEWA/kb/private/rules/a.md" | tr -d ' ')" = 2
check 'migration: the old clone holds no private store of its own' test -L "$OLDA/kb/private"
check 'migration: the old clone itself is still there' test -f "$OLDA/kb/search-kb.sh"
check 'migration: the output says it moved the store' grep -q "moved the private store $OLDA/kb/private to $NEWA/kb/private" "$BASE/adopt.out"
check 'migration: the output names the previous clone and says when to delete it' grep -q "left behind: the previous clone $OLDA .*Delete it once no agent session uses it" "$BASE/adopt.out"
check 'migration: the output says to close running sessions first' grep -q 'close every running agent session before --adopt' "$BASE/adopt.out"
check 'migration: the output says deleting the previous clone removes only the link' grep -q 'deleting the clone removes only the link' "$BASE/adopt.out"
check 'migration: with a private-url set, the store is the moved one and no fresh clone was made' test -z "$(git -C "$NEWA/kb/private" log --format=%s | grep -x remote || true)"
check 'migration: no WARN in the adopt output' bash -c '! grep -q WARN "$1"' _ "$BASE/adopt.out"
check 'migration: the old clone has a symlink at kb/private to the new store' test -L "$OLDA/kb/private" -a "$(readlink "$OLDA/kb/private")" = "$NEWA/kb/private"
printf 'written through the old root\n' > "$OLDA/kb/private/rules/via-old.md"
check 'migration: a write through the old root lands in the live store' test "$(cat "$NEWA/kb/private/rules/via-old.md")" = 'written through the old root'
AFTER_MOVE=$(store_state "$NEWA/kb/private")
printf '%s\n' "$OLDA" > "$HA/.config/mnemosyne/root"
adopt_run "$HA"
check 'migration rerun: --adopt succeeds' test "$ADOPT_RC" -eq 0
check 'migration rerun: no WARN, no "not a git clone"' bash -c '! grep -q "WARN\|not a git clone" "$1"' _ "$BASE/adopt.out"
check 'migration rerun: the symlink and the store are unchanged' test -L "$OLDA/kb/private" -a "$AFTER_MOVE" = "$(store_state "$NEWA/kb/private")"
rm -rf "$OLDA"
check 'deleting the old clone leaves the live store intact' test "$AFTER_MOVE" = "$(store_state "$NEWA/kb/private")"
check 'migration: no second private store was cloned or left as a temporary copy' test -z "$(find "$NEWA/kb" -maxdepth 1 -name 'private.adopt.*' | head -n 1)"
check 'migration: the adopting clone owns the alias file and the stable symlink' test "$(cat "$HA/.config/mnemosyne/root")" = "$NEWA" -a "$(readlink "$HA/.config/mnemosyne/home")" = "$NEWA"

# absent
HB=$(adopt_home absent)
NEWB=$(cd "$HB/Code/shell/mnemosyne" && pwd -P)
OLDB=$(cd "$HB/.agents" && pwd -P)  # legacy ~/.agents
in_home "$HB" "$OLDB/install.sh" > /dev/null 2>&1 || fail 'install.sh failed for the old clone (absent)'
adopt_run "$HB"
check 'migration, no private store: --adopt succeeds' test "$ADOPT_RC" -eq 0
check 'migration, no private store: nothing is created' test ! -e "$NEWB/kb/private"
check 'migration, no private store: it still names the stale clone' grep -q "left behind: the previous clone $OLDB" "$BASE/adopt.out"

# both
HC=$(adopt_home both)
OLDC=$(cd "$HC/.agents" && pwd -P)  # legacy ~/.agents
NEWC=$(cd "$HC/Code/shell/mnemosyne" && pwd -P)
make_private "$OLDC/kb/private"; make_private "$NEWC/kb/private"
printf 'only in the new one\n' > "$NEWC/kb/private/new-only.md"
BEFORE_OLD=$(store_state "$OLDC/kb/private"); BEFORE_NEW=$(store_state "$NEWC/kb/private")
in_home "$HC" "$OLDC/install.sh" > /dev/null 2>&1 || fail 'install.sh failed for the old clone (both)'
adopt_run "$HC"
check 'migration, both have a store: --adopt succeeds' test "$ADOPT_RC" -eq 0
check 'migration, both have a store: neither is changed' test "$BEFORE_OLD" = "$(store_state "$OLDC/kb/private")" -a "$BEFORE_NEW" = "$(store_state "$NEWC/kb/private")"
check 'migration, both have a store: one WARN names both' grep -q "both roots hold a private store ($OLDC/kb/private and $NEWC/kb/private)" "$BASE/adopt.out"

# a failed move leaves the old store in place
HD=$(adopt_home fail)
OLDD=$(cd "$HD/.agents" && pwd -P)  # legacy ~/.agents
NEWD=$(cd "$HD/Code/shell/mnemosyne" && pwd -P)
make_private "$OLDD/kb/private"
in_home "$HD" "$OLDD/install.sh" > /dev/null 2>&1 || fail 'install.sh failed for the old clone (fail)'
BEFORE=$(store_state "$OLDD/kb/private")
chmod a-w "$NEWD/kb"
adopt_run "$HD"
chmod u+w "$NEWD/kb"
check 'failed move: --adopt exits non-zero' test "$ADOPT_RC" -ne 0
check 'failed move: the old store is untouched' test "$BEFORE" = "$(store_state "$OLDD/kb/private")"
check 'failed move: nothing arrived in the new clone' test ! -e "$NEWD/kb/private"
check 'failed move: the alias file still names the old clone' test "$(cat "$HD/.config/mnemosyne/root")" = "$OLDD"
check 'failed move: the output says where the store still is' grep -q "the private store is still at $OLDD/kb/private" "$BASE/adopt.out"

# the copy path (another filesystem): forced here
HE=$(adopt_home copy)
OLDE=$(cd "$HE/.agents" && pwd -P)  # legacy ~/.agents
NEWE=$(cd "$HE/Code/shell/mnemosyne" && pwd -P)
make_private "$OLDE/kb/private"
in_home "$HE" "$OLDE/install.sh" > /dev/null 2>&1 || fail 'install.sh failed for the old clone (copy)'
BEFORE=$(store_state "$OLDE/kb/private")
adopt_run "$HE" MNEMOSYNE_MIGRATE_FORCE_COPY=1 MNEMOSYNE_MIGRATE_FAIL_AFTER_COPY=1
check 'copy path, failing after the copy: --adopt exits non-zero' test "$ADOPT_RC" -ne 0
check 'copy path, failing after the copy: the old store is untouched' test "$BEFORE" = "$(store_state "$OLDE/kb/private")"
check 'copy path, failing after the copy: no half-copied store is left' test ! -e "$NEWE/kb/private" -a -z "$(find "$NEWE/kb" -maxdepth 1 -name 'private.adopt.*' | head -n 1)"
adopt_run "$HE" MNEMOSYNE_MIGRATE_FORCE_COPY=1
check 'copy path: --adopt succeeds after the failed attempt' test "$ADOPT_RC" -eq 0
check 'copy path: the copy is byte for byte, with the same git status and head' test "$BEFORE" = "$(store_state "$NEWE/kb/private")"
check 'copy path: the old store is replaced by a symlink to the new one, the old clone stays' test "$(readlink "$OLDE/kb/private")" = "$NEWE/kb/private" -a -f "$OLDE/kb/search-kb.sh"
check 'copy path: no temporary copy is left' test -z "$(find "$NEWE/kb" -maxdepth 1 -name 'private.adopt.*' | head -n 1)"

# an interrupted copy leaves nothing in the public clone
mkdir -p "$BASE/slowbin"
cat > "$BASE/slowbin/cp" <<'EOF'
#!/bin/bash
# Test shim: the --adopt staging copy runs for real, then hangs so the test can interrupt it. Any other cp is real.
if [[ "${1:-}" == -Rp && "${@: -1}" == */kb/private.adopt.*/ ]]; then
  /bin/cp "$@"
  echo "$PPID" > "${SLOWCP_PIDFILE:?}"
  exec sleep 60
fi
exec /bin/cp "$@"
EOF
chmod +x "$BASE/slowbin/cp"
HK=$(adopt_home kill)
OLDK=$(cd "$HK/.agents" && pwd -P)  # legacy ~/.agents
NEWK=$(cd "$HK/Code/shell/mnemosyne" && pwd -P)
make_private "$OLDK/kb/private"
for n in $(seq 1 300); do printf 'note %s\n' "$n" > "$OLDK/kb/private/rules/n$n.md"; done
in_home "$HK" "$OLDK/install.sh" > /dev/null 2>&1 || fail 'install.sh failed for the old clone (kill)'
(cd "$NEWK" && git init -q && git add -A && git -c user.name=t -c user.email=t@t commit -q -m base)
BEFORE=$(store_state "$OLDK/kb/private")
STATUS_BEFORE=$(git -C "$NEWK" status --porcelain)
rm -f "$BASE/slowcp.pid"
(in_home "$HK" env PATH="$BASE/slowbin:$PATH" SLOWCP_PIDFILE="$BASE/slowcp.pid" MNEMOSYNE_MIGRATE_FORCE_COPY=1 "$NEWK/install.sh" --adopt > "$BASE/adopt-kill.out" 2>&1) &
KILL_BG=$!
for n in $(seq 1 100); do [[ -s "$BASE/slowcp.pid" ]] && break; sleep 0.2; done
check 'interrupted copy: the staging copy was running' test -s "$BASE/slowcp.pid"
check 'interrupted copy: part of the store sits in the staging directory while it runs' test -n "$(find "$NEWK/kb" -maxdepth 1 -name 'private.adopt.*' | head -n 1)"
KILL_RC=0
if [[ -s "$BASE/slowcp.pid" ]]; then kill -TERM "$(cat "$BASE/slowcp.pid")" 2>/dev/null || true; fi
wait "$KILL_BG" || KILL_RC=$?
check 'interrupted copy: no private.adopt.* directory is left in the clone' test -z "$(find "$NEWK/kb" -maxdepth 1 -name 'private.adopt.*' | head -n 1)"
check 'interrupted copy: git status of the clone is unchanged' test "$STATUS_BEFORE" = "$(git -C "$NEWK" status --porcelain)"
check 'interrupted copy: the old store is untouched and still a directory' test "$BEFORE" = "$(store_state "$OLDK/kb/private")" -a ! -L "$OLDK/kb/private"
check 'interrupted copy: the new clone has no private store' test ! -e "$NEWK/kb/private"
check 'interrupted copy: the alias file still names the old clone' test "$(cat "$HK/.config/mnemosyne/root")" = "$OLDK"

# a staging directory left by a killed run is removed on the next adopt, and nothing else
HS=$(adopt_home stale)
OLDS=$(cd "$HS/.agents" && pwd -P)  # legacy ~/.agents
NEWS=$(cd "$HS/Code/shell/mnemosyne" && pwd -P)
make_private "$OLDS/kb/private"
in_home "$HS" "$OLDS/install.sh" > /dev/null 2>&1 || fail 'install.sh failed for the old clone (stale)'
mkdir -p "$NEWS/kb/private.adopt.STALE1/rules" "$NEWS/kb/private.keep"
printf 'leftover\n' > "$NEWS/kb/private.adopt.STALE1/rules/leftover.md"
in_home "$HS" "$NEWS/install.sh" --adopt --dry-run > "$BASE/adopt-stale-dry.out" 2>&1 || fail 'install.sh --adopt --dry-run failed (stale)'
check 'stale staging: a dry run keeps it and says it would remove it' test -d "$NEWS/kb/private.adopt.STALE1" && grep -q "would remove $NEWS/kb/private.adopt.STALE1" "$BASE/adopt-stale-dry.out"
adopt_run "$HS"
check 'stale staging: --adopt succeeds' test "$ADOPT_RC" -eq 0
check 'stale staging: the leftover directory is gone and the output says so' bash -c '[[ ! -e "$1" ]] && grep -q "removed $1" "$2"' _ "$NEWS/kb/private.adopt.STALE1" "$BASE/adopt.out"
check 'stale staging: only the staging names are removed' test -d "$NEWS/kb/private.keep"
check 'stale staging: the store still moved' test -f "$NEWS/kb/private/rules/b.md"

# a failing child installer leaves the old install and the old store alone, and a rerun works
HH=$(adopt_home child)
OLDH=$(cd "$HH/.agents" && pwd -P)  # legacy ~/.agents
NEWH=$(cd "$HH/Code/shell/mnemosyne" && pwd -P)
make_private "$OLDH/kb/private"
set_private_url "$HH"
in_home "$HH" "$OLDH/install.sh" > /dev/null 2>&1 || fail 'install.sh failed for the old clone (child)'
BEFORE=$(store_state "$OLDH/kb/private")
cp "$NEWH/adapters/opencode/install.sh" "$BASE/opencode-install.orig"
printf '#!/usr/bin/env bash\nexit 1\n' > "$NEWH/adapters/opencode/install.sh"
adopt_run "$HH"
check 'failing child: --adopt exits non-zero' test "$ADOPT_RC" -ne 0
check 'failing child: the old store is untouched and still a directory' test "$BEFORE" = "$(store_state "$OLDH/kb/private")" -a ! -L "$OLDH/kb/private"
check 'failing child: nothing, and no fresh clone, is in the new clone' test ! -e "$NEWH/kb/private"
check 'failing child: the alias file still names the old clone' test "$(cat "$HH/.config/mnemosyne/root")" = "$OLDH"
check 'failing child: the stable symlink still points at the old clone' test "$(readlink "$HH/.config/mnemosyne/home")" = "$OLDH"
cp "$BASE/opencode-install.orig" "$NEWH/adapters/opencode/install.sh"
adopt_run "$HH"
check 'failing child, rerun: --adopt succeeds' test "$ADOPT_RC" -eq 0
check 'failing child, rerun: the old store moved, byte for byte' test "$BEFORE" = "$(store_state "$NEWH/kb/private")"
check 'failing child, rerun: the alias file names the new clone' test "$(cat "$HH/.config/mnemosyne/root")" = "$NEWH"

# dry run
HF=$(adopt_home dry)
OLDF=$(cd "$HF/.agents" && pwd -P)  # legacy ~/.agents
NEWF=$(cd "$HF/Code/shell/mnemosyne" && pwd -P)
make_private "$OLDF/kb/private"
in_home "$HF" "$OLDF/install.sh" > /dev/null 2>&1 || fail 'install.sh failed for the old clone (dry)'
BEFORE=$(store_state "$OLDF/kb/private")
in_home "$HF" "$NEWF/install.sh" --adopt --dry-run > "$BASE/adopt-dry.out" 2>&1 || fail 'install.sh --adopt --dry-run failed'
check 'dry run: it prints the plan to move the store' grep -q "would move the private store $OLDF/kb/private to $NEWF/kb/private" "$BASE/adopt-dry.out"
check 'dry run: it says the previous clone stays' grep -q "would leave the previous clone $OLDF" "$BASE/adopt-dry.out"
check 'dry run: nothing moved' test "$BEFORE" = "$(store_state "$OLDF/kb/private")" -a ! -e "$NEWF/kb/private"
check 'dry run: the alias file still names the old clone' test "$(cat "$HF/.config/mnemosyne/root")" = "$OLDF"

# the legacy location is never a target
HG="$BASE/no-legacy"
mkdir -p "$HG/.claude"
copy_repo "$HG/Code/shell/mnemosyne"
in_home "$HG" "$HG/Code/shell/mnemosyne/install.sh" > /dev/null 2>&1 || fail 'install.sh failed on a machine with no legacy location'
check 'a fresh machine installs without creating anything at the legacy location' test ! -e "$HG/.agents" -a ! -L "$HG/.agents"  # legacy ~/.agents

echo '== the list of per-machine setup steps that are not done'
HM="$BASE/setup"
mkdir -p "$HM/.claude"
copy_repo "$HM/Code/shell/mnemosyne"
copy_repo "$HM/second"
MCLONE=$(cd "$HM/Code/shell/mnemosyne" && pwd -P)
MCONF="$HM/.config/mnemosyne"
setup_run () { # output file, clone, install args... (EXTRA holds extra env assignments)
  local out="$1" clone="$2"; shift 2
  in_home "$HM" env -u AGENT_EVALS_CONFIG_DIR -u KB_SEMANTIC_HOME -u KB_SEMANTIC_PYTHON ${EXTRA[@]+"${EXTRA[@]}"} "$clone/install.sh" "$@" > "$out" 2>&1 \
    || fail "install.sh failed for $out"
}
listed () { grep -q "^  \[ \.\. \]   $1:" "$2"; }
not_listed () { ! listed "$1" "$2"; }
last_line () { test "$(tail -n 1 "$1")" = 'mnemosyne installed'; }
EXTRA=()

setup_run "$BASE/setup-dry.out" "$MCLONE" --dry-run
for item in 'private KB store' 'leak check' 'reviewer token' 'semantic search'; do
  check "setup list, dry run: it lists $item" listed "$item" "$BASE/setup-dry.out"
done
check 'setup list, dry run: mnemosyne installed stays the last line' last_line "$BASE/setup-dry.out"

setup_run "$BASE/setup-none.out" "$MCLONE"
check 'setup list: it has a header' grep -q 'optional setup not done on this machine:' "$BASE/setup-none.out"
check 'setup list: private store, and it says private-url is missing too' grep -q "private KB store: $MCLONE/kb/private is absent ($MCONF/private-url is missing too).*Set up the private KB store" "$BASE/setup-none.out"
check 'setup list: leak check names its list and its runbook' grep -q "leak check: $MCONF/public-repos is missing.*Add a public repo to the leak guard" "$BASE/setup-none.out"
check 'setup list: no judge line while public-repos is missing' not_listed 'leak check judge' "$BASE/setup-none.out"
check 'setup list: reviewer token names the file and the command' grep -q "reviewer token: $HM/.config/agent-evals/claude-token is missing, so the scheduled job does nothing.*kb/kb-learn token set" "$BASE/setup-none.out"
check 'setup list: semantic search names the setup script' grep -q "semantic search: .*$MCLONE/kb/setup-semantic.sh" "$BASE/setup-none.out"
check 'setup list: mnemosyne installed stays the last line' last_line "$BASE/setup-none.out"

setup_run "$BASE/setup-second.out" "$HM/second"
check 'setup list: a non-owner clone prints none' bash -c '! grep -q "optional setup not done\|private KB store:\|reviewer token:" "$1"' _ "$BASE/setup-second.out"
check 'setup list, non-owner: mnemosyne installed stays the last line' last_line "$BASE/setup-second.out"

mkdir -p "$MCONF" "$MCLONE/kb/private"
setup_run "$BASE/setup-store.out" "$MCLONE"
check 'setup list: an existing kb/private drops the private store line' not_listed 'private KB store' "$BASE/setup-store.out"
rmdir "$MCLONE/kb/private"
: > "$MCONF/private-url"
setup_run "$BASE/setup-url.out" "$MCLONE"
check 'setup list: with private-url set, the store line stays' listed 'private KB store' "$BASE/setup-url.out"
check 'setup list: with private-url set, it does not call it missing' bash -c '! grep -q "is missing too" "$1"' _ "$BASE/setup-url.out"
setup_run "$BASE/setup-url-empty-dry.out" "$MCLONE" --dry-run
check 'setup list, dry run: an empty private-url clones nothing, so the store line stays' listed 'private KB store' "$BASE/setup-url-empty-dry.out"
printf '%s\n' '<private-store-git-url>' > "$MCONF/private-url"
setup_run "$BASE/setup-url-dry.out" "$MCLONE" --dry-run
check 'setup list, dry run: a store that would be cloned is not listed' not_listed 'private KB store' "$BASE/setup-url-dry.out"
check 'setup list, dry run: the rest of the list is printed' listed 'reviewer token' "$BASE/setup-url-dry.out"
: > "$MCONF/private-url"
mkdir -p "$MCLONE/kb/private"

: > "$MCONF/public-repos"
setup_run "$BASE/setup-repos.out" "$MCLONE"
check 'setup list: an existing public-repos drops the leak check line' not_listed 'leak check' "$BASE/setup-repos.out"
check 'setup list: public-repos without leak-check.json lists the judge' grep -q "leak check judge: $MCONF/leak-check.json is missing" "$BASE/setup-repos.out"
: > "$MCONF/leak-check.json"
setup_run "$BASE/setup-judge.out" "$MCLONE"
check 'setup list: an existing leak-check.json drops the judge line' not_listed 'leak check judge' "$BASE/setup-judge.out"

mkdir -p "$HM/.config/agent-evals"
: > "$HM/.config/agent-evals/claude-token"
setup_run "$BASE/setup-token.out" "$MCLONE"
check 'setup list: an existing token file drops the reviewer line' not_listed 'reviewer token' "$BASE/setup-token.out"
check 'setup list: semantic search is still listed' listed 'semantic search' "$BASE/setup-token.out"

mkdir -p "$HM/.local/share/agent-kb/venv/bin"
: > "$HM/.local/share/agent-kb/venv/bin/python"
chmod +x "$HM/.local/share/agent-kb/venv/bin/python"
setup_run "$BASE/setup-all.out" "$MCLONE"
check 'setup list: nothing is printed when everything is set up' bash -c '! grep -q "optional setup not done\|^  \[ \.\. \]   " "$1"' _ "$BASE/setup-all.out"
check 'setup list, all set up: mnemosyne installed stays the last line' last_line "$BASE/setup-all.out"

rm "$HM/.config/agent-evals/claude-token"
EXTRA=('AGENT_EVALS_CONFIG_DIR=~/evals' "KB_SEMANTIC_HOME=$HM/semantic")
mkdir -p "$HM/evals"
: > "$HM/evals/claude-token"
setup_run "$BASE/setup-override.out" "$MCLONE"
check 'setup list: a token in AGENT_EVALS_CONFIG_DIR does not count' grep -q "reviewer token: $HM/.config/agent-evals/claude-token is missing" "$BASE/setup-override.out"
check 'setup list: with AGENT_EVALS_CONFIG_DIR set, the command unsets it' grep -q "env -u AGENT_EVALS_CONFIG_DIR $MCLONE/kb/kb-learn token set" "$BASE/setup-override.out"
check 'setup list: KB_SEMANTIC_HOME is honoured' listed 'semantic search' "$BASE/setup-override.out"
: > "$HM/.config/agent-evals/claude-token"
mkdir -p "$HM/semantic/venv/bin"
mv "$HM/.local/share/agent-kb/venv/bin/python" "$HM/semantic/venv/bin/python"
setup_run "$BASE/setup-semantic-home.out" "$MCLONE"
check 'setup list: a venv in KB_SEMANTIC_HOME counts as set up' bash -c '! grep -q "optional setup not done" "$1"' _ "$BASE/setup-semantic-home.out"
EXTRA=("KB_SEMANTIC_PYTHON=$HM/semantic/venv/bin/python")
setup_run "$BASE/setup-override-set.out" "$MCLONE"
check 'setup list: the default token and KB_SEMANTIC_PYTHON count as set up' bash -c '! grep -q "optional setup not done" "$1"' _ "$BASE/setup-override-set.out"
EXTRA=("KB_SEMANTIC_PYTHON=$HM/absent/python")
setup_run "$BASE/setup-python-absent.out" "$MCLONE"
check 'setup list: a KB_SEMANTIC_PYTHON that is not there is listed' listed 'semantic search' "$BASE/setup-python-absent.out"
EXTRA=("KB_SEMANTIC_HOME=$HM/semantic" "KB_SEMANTIC_PYTHON=$HM/absent/python")
setup_run "$BASE/setup-python-wins.out" "$MCLONE"
check 'setup list: KB_SEMANTIC_PYTHON wins over KB_SEMANTIC_HOME' listed 'semantic search' "$BASE/setup-python-wins.out"
EXTRA=()
check 'setup list, --adopt dry run: a store that is about to move is not listed' not_listed 'private KB store' "$BASE/adopt-dry.out"
check 'setup list, --adopt dry run: the list is printed' listed 'reviewer token' "$BASE/adopt-dry.out"

echo '== no scheduler or notification tool was called by any install in this suite'
check 'launchctl, systemctl and osascript were never called (KB_LEARN_TEST was set in the suite and stripped for every install)' test ! -s "$FAKE_SCHEDULE_LOG"

echo ''
echo "Passed: $PASS, Failed: $FAIL"
[[ "$FAIL" -eq 0 ]]
