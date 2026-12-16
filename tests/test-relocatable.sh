#!/usr/bin/env bash
# agent-home must run from any clone path. Two parts: a repo-wide scan for hard-coded ~/.agents defaults,
# and real installs of copies of this repo into fake homes (one at a path of its own beside a foreign
# ~/.agents, one in the default layout). Never touches the real HOME.
#
# The scan skips tests (they model the default layout), kb/evals (its throwaway home is home/.agents),
# kb/entries (history), the legacy cutover files and the legacy runbook section.

set -euo pipefail

export GIT_CONFIG_NOSYSTEM=1
unset AGENT_HOME KB_ROOT KB_PRIVATE_DIR KB_ENTRIES_DIR KB_SEARCH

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

echo '== no hard-coded ~/.agents defaults'
SCAN=$(git -C "$ROOT" ls-files -co --exclude-standard | grep -vE '^(kb/entries/|kb/evals/|kb/learn/evals/|tests/|cutover\.sh$|rollback\.sh$)' \
  | grep -vE '(^|/)(tests?|test-[^/]*|test_[^/]*)(/|$)' | (cd "$ROOT" && python3 -I -c '
import re, sys
bad = re.compile(r"\$HOME/\.agents|~/\.agents(?![.\-\w])|/\.agents/")
allowed = ("${AGENT_HOME:-$HOME/.agents}", "${AGENT_HOME:-~/.agents}")
for path in sys.stdin.read().split():
    try:
        text = open(path, encoding="utf-8").read()
    except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
        continue
    legacy = False
    for number, line in enumerate(text.splitlines(), 1):
        if path == "docs/runbooks.md" and line.startswith("## "):
            legacy = line.startswith("## Move a machine from the dotfiles layout")
        if legacy or "by default" in line:
            continue
        for form in allowed:
            line = line.replace(form, "")
        if bad.search(line):
            print("%s:%d: %s" % (path, number, line.strip()[:120]))
')) || true
if [[ -z "$SCAN" ]]; then pass 'no code or instruction file hard-codes ~/.agents'; else fail 'hard-coded ~/.agents found'; echo "$SCAN" | head -20; fi

echo '== fake claude'
mkdir -p "$BASE/bin" "$BASE/tmp"
cat > "$BASE/bin/claude" <<'EOF'
#!/usr/bin/env bash
echo "$*" >> "${FAKE_CLAUDE_LOG:?}"
EOF
chmod +x "$BASE/bin/claude"

copy_repo () { # destination
  mkdir -p "$1"
  git -C "$ROOT" ls-files -co --exclude-standard -z | (cd "$ROOT" && cpio -pdm0 "$1" 2>/dev/null)
}
in_home () { # home command...
  local home="$1"; shift
  env -u AGENT_HOME HOME="$home" AGENT_HOME_CLAUDE_BIN="$BASE/bin/claude" FAKE_CLAUDE_LOG="$BASE/claude.log" \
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
  check "$label: no WARN about the root" bash -c '! grep -q "is neither" "$1"' _ "$out"
  check "$label: CLAUDE.md links into the clone" test "$(readlink "$home/.claude/CLAUDE.md")" = "$real/adapters/claude/CLAUDE.md"
  check "$label: hooks link into the clone" test "$(readlink "$home/.claude/hooks")" = "$real/adapters/claude/hooks"
  check "$label: kb links into the clone" test "$(readlink "$home/.claude/kb")" = "$real/kb"
  check "$label: alias file names the clone" test "$(cat "$home/.config/agent-home/root")" = "$real"
  check "$label: alias file is mode 644" test "$(ls -l "$home/.config/agent-home/root" | cut -c1-10)" = '-rw-r--r--'
  check "$label: the plugin marketplace is added from the clone" grep -qxF "plugin marketplace add $real --scope user" "$BASE/claude.log"
  check "$label: the plugin install is attempted" grep -qxF "plugin install agent-home@agent-home --scope user" "$BASE/claude.log"
  : > "$BASE/claude.log"

  local ctx="$BASE/ctx-$label.out" search="$BASE/search-$label.out" learn="$BASE/learn-$label.out"
  (cd "$home" && in_home "$home" "$home/.claude/hooks/kb-session-context.sh" < /dev/null > "$ctx" 2>&1) || true
  check "$label: the session hook, run through the ~/.claude link, prints the clone as root" test "$(head -n 1 "$ctx")" = "agent-home root: $real"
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

echo '== a clone at its own path, beside a foreign ~/.agents'
H1="$BASE/work-laptop"
CLONE1="$H1/Code/shell/agent-home"
mkdir -p "$H1/.agents/notes" "$H1/.claude" "$H1/.config"
printf 'unrelated work file\n' > "$H1/.agents/FOREIGN.md"
printf 'x\n' > "$H1/.agents/notes/n.txt"
copy_repo "$CLONE1"
foreign_state () { (cd "$H1" && find .agents | sort && find .agents -type f -exec cksum {} + | sort); }
FOREIGN_BEFORE=$(foreign_state)
: > "$BASE/claude.log"
in_home "$H1" "$CLONE1/install.sh" > "$BASE/install-1.out" 2>&1 || fail 'install.sh failed for the clone at its own path'
assert_installed 'own path' "$H1" "$CLONE1" "$BASE/install-1.out"
check 'own path: the foreign ~/.agents is byte-identical and has no new file' test "$FOREIGN_BEFORE" = "$(foreign_state)"
check 'own path: a foreign ~/.agents file is not exempt from delegation' bash -c 'printf "%s" "$1" | grep -q "\"deny\""' _ "$(delegation "$H1" "$H1/.claude/hooks/enforce-delegation.sh" "$H1/.agents/FOREIGN.md")"
in_home "$H1" "$CLONE1/install.sh" > "$BASE/install-1b.out" 2>&1 || fail 'second install.sh failed for the clone at its own path'
check 'own path: a second install is idempotent' grep -q 'agent-home installed' "$BASE/install-1b.out"

echo '== AGENT_HOME precedence'
DECOY="$BASE/decoy"
mkdir -p "$DECOY/kb" "$BASE/not-a-clone"
: > "$DECOY/kb/search-kb.sh"
REAL1=$(cd "$CLONE1" && pwd -P)
HOOK1="$H1/.claude/hooks/kb-session-context.sh"
first_line () { (cd "$H1" && env HOME="$H1" TMPDIR="$BASE/tmp" "$@" "$HOOK1" < /dev/null 2>&1 | head -n 1); }
check 'a valid AGENT_HOME wins over the script location' test "$(first_line AGENT_HOME="$DECOY")" = "agent-home root: $DECOY"
check 'an AGENT_HOME that is not a clone is ignored' test "$(first_line AGENT_HOME="$BASE/not-a-clone")" = "agent-home root: $REAL1"
ENVFILE="$BASE/claude-env"; : > "$ENVFILE"
(cd "$H1" && in_home "$H1" env CLAUDE_ENV_FILE="$ENVFILE" "$HOOK1" < /dev/null > /dev/null 2>&1) || true
check 'the session hook exports AGENT_HOME through CLAUDE_ENV_FILE' test "$(cat "$ENVFILE")" = "export AGENT_HOME=$REAL1"

echo '== a decoy AGENT_HOME in the environment does not steer the installer'
H3="$BASE/decoy-home"
CLONE3="$H3/clone"
mkdir -p "$H3/.claude"
copy_repo "$CLONE3"
: > "$BASE/claude.log"
env HOME="$H3" AGENT_HOME="$DECOY" AGENT_HOME_CLAUDE_BIN="$BASE/bin/claude" FAKE_CLAUDE_LOG="$BASE/claude.log" TMPDIR="$BASE/tmp" "$CLONE3/install.sh" > "$BASE/install-3.out" 2>&1 || fail 'install.sh failed with a decoy AGENT_HOME'
REAL3=$(cd "$CLONE3" && pwd -P)
check 'decoy: links point into the clone it ran from' test "$(readlink "$H3/.claude/kb")" = "$REAL3/kb"
check 'decoy: the alias names the clone it ran from' test "$(cat "$H3/.config/agent-home/root")" = "$REAL3"

echo '== the default layout (clone at ~/.agents)'
H2="$BASE/mac"
mkdir -p "$H2/.claude"
copy_repo "$H2/.agents"
: > "$BASE/claude.log"
in_home "$H2" "$H2/.agents/install.sh" > "$BASE/install-2.out" 2>&1 || fail 'install.sh failed for the default layout'
assert_installed 'default layout' "$H2" "$H2/.agents" "$BASE/install-2.out"

echo ''
echo "Passed: $PASS, Failed: $FAIL"
[[ "$FAIL" -eq 0 ]]
