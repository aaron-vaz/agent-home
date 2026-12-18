#!/usr/bin/env bash
# Runs cutover.sh and rollback.sh against fake homes built like the old layout.
# Never touches the real HOME; no network.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
PASS=0
FAIL=0
TMP=$(cd "$(mktemp -d)" && pwd -P)
trap 'rm -rf "$TMP"' EXIT

# macOS's system gitconfig sets credential.helper=osxkeychain, which pops dialogs under a fake HOME
export GIT_CONFIG_NOSYSTEM=1
mkdir -p "$TMP/githome"

pass () { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail () { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }
check () { # description, command...
  local desc="$1"; shift
  if "$@" >/dev/null 2>&1; then pass "$desc"; else fail "$desc"; fi
}
same () { # description, expected, actual
  if [[ "$2" == "$3" ]]; then pass "$1"; else fail "$1"; diff <(echo "$2") <(echo "$3") | head -10 | sed 's/^/      /' || true; fi
}
git_t () { HOME="$TMP/githome" git -c user.name=t -c user.email=t@example.invalid "$@"; }

echo '== bash -n'
for s in cutover.sh rollback.sh tests/test-cutover.sh; do
  check "bash -n $s" bash -n "$ROOT/$s"
done
if command -v shellcheck >/dev/null 2>&1; then
  check 'shellcheck' shellcheck "$ROOT/cutover.sh" "$ROOT/rollback.sh" "$ROOT/tests/test-cutover.sh"
else
  echo '  shellcheck not installed, skipped'
fi

# The staging repo may have no commit yet: clone from a committed throwaway copy.
SRC="$TMP/src"
mkdir -p "$SRC"
rsync -a --exclude .git --exclude 'kb/index.*' --exclude __pycache__ "$ROOT/" "$SRC/"
git_t -C "$SRC" init -q
git_t -C "$SRC" add -A
git_t -C "$SRC" commit -q -m 'throwaway copy for the cutover test'

tree_list () { # listing of a tree: names and link targets, without .git internals and generated files
  (cd "$1" && find . -name .git -prune -o -name __pycache__ -prune -o ! -name 'index.*' -print | sort | while IFS= read -r p; do
    if [[ -L "$p" ]]; then echo "$p -> $(readlink "$p")"; else echo "$p"; fi
  done)
}
links_list () { # path -> target of every harness link
  local h="$1" d
  {
    for d in "$h/.claude" "$h/.opencode" "$h/.config/opencode"; do
      if [[ -d "$d" ]]; then find "$d" -maxdepth 1 -type l; fi
    done
    if [[ -L "$h/.mcp.json" ]]; then echo "$h/.mcp.json"; fi
  } | sort | while IFS= read -r p; do echo "$p -> $(readlink "$p")"; done
}

build_world () { # home, dotfiles dir
  local h="$1" dot="$2" e f d
  mkdir -p "$dot/claude" "$dot/opencode" "$h/.agents/kb" "$h/.agents/skills" "$h/.claude" "$h/.opencode" "$h/.config/opencode"
  rsync -a --exclude 'index.*' --exclude __pycache__ "$ROOT/kb/" "$dot/kb/"
  rsync -a "$ROOT/adapters/claude/" "$dot/claude/.claude/"
  cp "$ROOT/global/AGENTS.md" "$ROOT/global/persona.md" "$dot/claude/.claude/"
  rsync -a "$ROOT/skills/" "$dot/claude/.claude/skills/"
  echo 'old' > "$dot/claude/.claude/.gitignore"
  rsync -a "$ROOT/adapters/opencode/" "$dot/opencode/.opencode/"

  # old ~/.agents/kb: symlinks into the dotfiles, as before the move
  for e in "$dot/kb"/* "$dot/kb"/.[!.]*; do
    if [[ -e "$e" ]]; then ln -s "$e" "$h/.agents/kb/$(basename "$e")"; fi
  done
  # per-machine state
  mkdir -p "$h/.agents/kb/private"
  cp -R "$ROOT/kb/evals/fixtures/kb/private/." "$h/.agents/kb/private/"
  git_t -C "$h/.agents/kb/private" init -q
  git_t -C "$h/.agents/kb/private" add -A
  git_t -C "$h/.agents/kb/private" commit -q -m 'private store'
  echo '{"routes":[]}' > "$h/.agents/kb/action-routes.local.json"
  printf '2026-01-01T00:00:00Z\tsome-slug\tpublic\n' > "$h/.agents/kb/usage.log"
  echo 'stray' > "$h/.agents/kb/stray-notes.txt"
  mkdir -p "$h/.agents/kb-backup" "$h/.agents/kb-migration"
  echo 'old' > "$h/.agents/kb-backup/dump.txt"
  echo 'old' > "$h/.agents/kb-migration/plan.txt"
  mkdir -p "$h/.agents/skills/aws-foo" "$h/.agents/skills/rex"
  echo '# aws foo' > "$h/.agents/skills/aws-foo/SKILL.md"
  echo '# installed rex, not the repo one' > "$h/.agents/skills/rex/SKILL.md"

  # old ~/.claude, ~/.mcp.json, opencode links
  for f in AGENTS.md CLAUDE.md persona.md settings.json mcp.json README.md .gitignore; do
    if [[ -e "$dot/claude/.claude/$f" ]]; then ln -s "$dot/claude/.claude/$f" "$h/.claude/$f"; fi
  done
  for d in agents hooks rules references scripts startup tests workflows skills; do
    if [[ -d "$dot/claude/.claude/$d" ]]; then ln -s "$dot/claude/.claude/$d" "$h/.claude/$d"; fi
  done
  ln -s "$h/.agents/kb" "$h/.claude/kb"
  ln -s "$h/.claude/mcp.json" "$h/.mcp.json"
  for f in AGENTS.md settings.json opencode.json skills snippet learnings; do
    if [[ -e "$dot/opencode/.opencode/$f" ]]; then ln -s "$dot/opencode/.opencode/$f" "$h/.config/opencode/$f"; fi
  done
  ln -s "$h/.agents/kb" "$h/.opencode/kb"
  # a regular file in ~/.claude must survive
  echo 'mine' > "$h/.claude/command-log.txt"
}

# Shapes seen on the live machine: real opencode dirs holding nested links into the old root,
# a user file next to them, installer content in the old skills dir, and a regular opencode.json.
live_shapes () { # home, dotfiles dir
  local h="$1" dot="$2" o="$1/.config/opencode"
  rm -f "$o/skills" "$o/snippet" "$o/opencode.json"
  mkdir -p "$o/skills" "$o/snippet"
  ln -s "$dot/opencode/.opencode/skills" "$o/skills/skills"
  ln -s "$dot/opencode/.opencode/snippet" "$o/snippet/snippet"
  echo '{"mine":true}' > "$o/snippet/config.jsonc"
  echo '{"omarchy":true}' > "$o/opencode.json"
  echo 'old backup' > "$o/settings.json.pre-agent-home" # legacy agent-home
  mkdir -p "$dot/claude/.claude/skills/synced/x" "$dot/claude/.claude/skills/.trash/y"
  echo 'synced' > "$dot/claude/.claude/skills/synced/x/f"
  echo 'trash' > "$dot/claude/.claude/skills/.trash/y/f"
}

expect_link () { # link path, expected target
  if [[ -L "$1" && "$(readlink "$1")" == "$2" && -e "$1" ]]; then pass "$1 -> $2"; else fail "$1 should link to $2 (is $(readlink "$1" 2>/dev/null || echo none))"; fi
}

# ------------------------------------------------------------------ world A
H="$TMP/homeA"; DOT="$TMP/dotA"
build_world "$H" "$DOT"
live_shapes "$H" "$DOT"
PRIV_HEAD=$(git_t -C "$H/.agents/kb/private" rev-parse HEAD)
OLD_AGENTS=$(tree_list "$H/.agents")
OLD_LINKS=$(links_list "$H")
before=$(tree_list "$H")
check 'old world has a link into the dotfiles' grep -q "$DOT/claude/.claude/settings.json" <<< "$OLD_LINKS"

echo '== dry run'
HOME="$H" "$ROOT/cutover.sh" --dry-run --source "$SRC" > "$TMP/dry.out" 2>&1 || fail 'dry run exited non-zero'
after=$(tree_list "$H")
same 'dry run changes nothing' "$before" "$after"
check 'dry run printed "would"' grep -q 'would' "$TMP/dry.out"
check 'dry run derived the old root' grep -q "old root: $DOT" "$TMP/dry.out"
check 'dry run created no meta dir' bash -c "! ls -d '$H'/.agents-cutover-* >/dev/null 2>&1"

echo '== real run'
HOME="$H" "$ROOT/cutover.sh" --source "$SRC" --skip-claude-check > "$TMP/run.out" 2>&1 || { fail 'cutover.sh failed'; tail -30 "$TMP/run.out"; }
META=$(ls -d "$H"/.agents-cutover-* 2>/dev/null | head -1 || true)
PRE=$(ls -d "$H"/.agents.pre-move-* 2>/dev/null | head -1 || true)
A="$H/.agents"
check 'cutover printed OK' grep -q '^cutover OK' "$TMP/run.out"
check 'search outputs identical (own verify)' grep -q 'queries identical to the baseline' "$TMP/run.out"
check 'meta dir exists' test -d "$META"
check 'pre-move backup exists' test -d "$PRE"
check 'new ~/.agents is a git clone' git -C "$A" rev-parse --git-dir
same 'clone origin is the source' "$SRC" "$(git -C "$A" remote get-url origin)"
same 'kb/private HEAD carried' "$PRIV_HEAD" "$(git -C "$A/kb/private" rev-parse HEAD)"
same 'kb/private clean' '' "$(git -C "$A/kb/private" status --porcelain)"
check 'action-routes.local.json carried' test -f "$A/kb/action-routes.local.json"
check 'usage.log carried' test -f "$A/kb/usage.log"
check 'skills/aws-foo carried' test -f "$A/skills/aws-foo/SKILL.md"
check 'skills/aws-foo untracked and ignored' git -C "$A" check-ignore -q skills/aws-foo
same 'skills/aws-foo not in git status' '' "$(git -C "$A" status --porcelain -- skills/aws-foo)"
same 'skills/rex is the repo copy' '' "$(diff -r "$SRC/skills/rex" "$A/skills/rex" || true)"
check 'rex difference was reported' grep -q 'skills/rex: in the repo, DIFFERS' "$TMP/run.out"
check 'stray file listed' grep -q 'stray-notes.txt' "$TMP/run.out"
check 'kb-backup listed' grep -q 'kb-backup' "$TMP/run.out"
check 'kb-migration listed' grep -q 'kb-migration' "$TMP/run.out"
check 'stray file not carried' test ! -e "$A/kb/stray-notes.txt"
check 'stray file kept in the pre-move backup' test -f "$PRE/kb/stray-notes.txt"
check 'kb-backup kept in the pre-move backup' test -f "$PRE/kb-backup/dump.txt"
check 'old private store kept in the pre-move backup' test -d "$PRE/kb/private/.git"
check 'baseline recorded' test -s "$META/baseline/q1.txt"
check 'old links recorded' grep -q "$DOT/claude/.claude/AGENTS.md" "$META/links.tsv"
check 'rollback.sh copied into the meta dir' test -x "$META/rollback.sh"
check 'chained ~/.mcp.json recorded' grep -qF "$H/.mcp.json	$H/.claude/mcp.json" "$META/links.tsv"
check 'chained ~/.mcp.json removed and recorded' grep -qF "$H/.mcp.json	$H/.claude/mcp.json" "$META/removed.tsv"
check 'synced/ carried' test -f "$A/skills/synced/x/f"
check '.trash/ carried' test -f "$A/skills/.trash/y/f"
check 'synced/ ignored by git' git -C "$A" check-ignore -q skills/synced/x
check '.trash/ ignored by git' git -C "$A" check-ignore -q skills/.trash/y
same 'synced/ not in git status' '' "$(git -C "$A" status --porcelain -- skills/synced skills/.trash)"
check 'carried.txt lists synced' grep -qx 'skills/synced' "$META/carried.txt"
check 'carried.txt lists .trash' grep -qx 'skills/.trash' "$META/carried.txt"
check 'real opencode skills dir stays a dir' bash -c "[[ -d '$H/.config/opencode/skills' && ! -L '$H/.config/opencode/skills' ]]"
check 'real opencode snippet dir stays a dir' bash -c "[[ -d '$H/.config/opencode/snippet' && ! -L '$H/.config/opencode/snippet' ]]"
same 'user file in snippet/ untouched' '{"mine":true}' "$(cat "$H/.config/opencode/snippet/config.jsonc")"
same 'nested link in skills/ untouched' "$DOT/opencode/.opencode/skills" "$(readlink "$H/.config/opencode/skills/skills")"
check 'verify warned about the real dirs' grep -q 'WARN: .*/.config/opencode/snippet is a real file or directory' "$TMP/run.out"
check 'verify warned about the nested link' grep -q 'left pointing into the old root' "$TMP/run.out"
same 'opencode.json moved aside' '{"omarchy":true}' "$(cat "$H/.config/opencode/opencode.json.pre-mnemosyne")"
check 'moved-aside recorded' grep -qF "$H/.config/opencode/opencode.json	$H/.config/opencode/opencode.json.pre-mnemosyne" "$META/moved-aside.tsv"

check 'legacy .pre-agent-home backup found before the install' grep -qF "$H/.config/opencode/settings.json	$H/.config/opencode/settings.json.pre-agent-home" "$META/aside-before.tsv" # legacy agent-home
check 'legacy backup not recorded as moved by the install' bash -c "! grep -qF 'settings.json.pre-agent-home' '$META/moved-aside.tsv'" # legacy agent-home

C="$A/adapters/claude"
expect_link "$H/.claude/CLAUDE.md" "$C/CLAUDE.md"
expect_link "$H/.claude/persona.md" "$A/global/persona.md"
for f in settings.json mcp.json README.md; do expect_link "$H/.claude/$f" "$C/$f"; done
for d in agents hooks rules references scripts startup tests workflows; do expect_link "$H/.claude/$d" "$C/$d"; done
if [[ "$(uname -s)" == Darwin ]]; then
  expect_link "$H/.claude/skills" "$A/skills"
else
  # off macOS install.sh runs link-skills.sh: a real directory with one link per skill
  check '~/.claude/skills is a real directory' bash -c "[[ -d '$H/.claude/skills' && ! -L '$H/.claude/skills' ]]"
  for skill in "$A"/skills/*; do
    [[ -e "$skill" ]] || continue
    case "$(basename "$skill")" in .*|*.bak) continue ;; esac
    expect_link "$H/.claude/skills/$(basename "$skill")" "$skill"
  done
fi
expect_link "$H/.claude/kb" "$A/kb"
expect_link "$H/.mcp.json" "$C/mcp.json"
expect_link "$H/.opencode/kb" "$A/kb"
for f in AGENTS.md settings.json opencode.json; do expect_link "$H/.config/opencode/$f" "$A/adapters/opencode/$f"; done
check 'no ~/.claude/AGENTS.md' test ! -e "$H/.claude/AGENTS.md"
check 'no ~/.claude/AGENTS.md link' test ! -L "$H/.claude/AGENTS.md"
check 'no ~/.claude/.gitignore link' test ! -L "$H/.claude/.gitignore"
same 'regular file in ~/.claude untouched' mine "$(cat "$H/.claude/command-log.txt")"
same 'no link into the old dotfiles left' '0' "$(links_list "$H" | grep -c "$DOT" || true)"
check 'old dotfiles untouched' test -f "$DOT/claude/.claude/settings.json"
check 'search-kb works in the new tree' bash -c "'$A/kb/search-kb.sh' --no-private --type feedback --brief | grep -q ."

echo '== rollback'
mid=$(tree_list "$H")
HOME="$H" "$META/rollback.sh" "$META" --dry-run > "$TMP/rb-dry.out" 2>&1 || fail 'rollback dry run exited non-zero'
same 'rollback dry run changes nothing' "$mid" "$(tree_list "$H")"
HOME="$H" "$META/rollback.sh" "$META" > "$TMP/rb.out" 2>&1 || { fail 'rollback.sh failed'; tail -20 "$TMP/rb.out"; }
same '~/.agents equals the old tree' "$OLD_AGENTS" "$(tree_list "$H/.agents")"
same 'old links recreated with the same targets' "$OLD_LINKS" "$(links_list "$H")"
FAILED=$(ls -d "$H"/.agents.failed-* 2>/dev/null | head -1 || true)
check 'new tree kept as ~/.agents.failed-*' test -e "$FAILED/.git"
check 'new tree kept its search script' test -f "$FAILED/kb/search-kb.sh"
same 'old private store HEAD back' "$PRIV_HEAD" "$(git_t -C "$H/.agents/kb/private" rev-parse HEAD)"
check 'pre-move dir consumed' test ! -e "$PRE"
same '~/.mcp.json original target back' "$H/.claude/mcp.json" "$(readlink "$H/.mcp.json")"
check 'opencode.json is a regular file again' bash -c "[[ -f '$H/.config/opencode/opencode.json' && ! -L '$H/.config/opencode/opencode.json' ]]"
same 'opencode.json content restored' '{"omarchy":true}' "$(cat "$H/.config/opencode/opencode.json")"
check 'no .pre-mnemosyne left' test ! -e "$H/.config/opencode/opencode.json.pre-mnemosyne"
same 'user file in snippet/ still untouched' '{"mine":true}' "$(cat "$H/.config/opencode/snippet/config.jsonc")"
same 'nested link in snippet/ still untouched' "$DOT/opencode/.opencode/snippet" "$(readlink "$H/.config/opencode/snippet/snippet")"
check 'old skills content intact' test -f "$DOT/claude/.claude/skills/synced/x/f"
check 'old ~/.claude/AGENTS.md link is back' test "$(readlink "$H/.claude/AGENTS.md")" = "$DOT/claude/.claude/AGENTS.md"
HOME="$H" "$META/rollback.sh" "$META" > "$TMP/rb2.out" 2>&1 || fail 'second rollback exited non-zero'
check 'second rollback is a no-op' grep -q 'already rolled back' "$TMP/rb2.out"

echo '== rollback refuses when the backup is gone'
H2="$TMP/homeG"; build_world "$H2" "$TMP/dotG"
HOME="$H2" "$ROOT/cutover.sh" --source "$SRC" --skip-claude-check > "$TMP/g.out" 2>&1 || fail 'cutover in world G failed'
META_G=$(ls -d "$H2"/.agents-cutover-* | head -1)
mv "$(cat "$META_G/pre-move-path")" "$TMP/gone"
if HOME="$H2" "$META_G/rollback.sh" "$META_G" > "$TMP/g-rb.out" 2>&1; then fail 'rollback ran without a backup'; else pass 'rollback refused'; fi
check 'refusal says the backup is gone' grep -q 'is gone' "$TMP/g-rb.out"
check 'new ~/.agents left alone' test -e "$H2/.agents/.git"

echo '== swap race: the second mv fails'
HE="$TMP/homeE"; build_world "$HE" "$TMP/dotE"
OLD_E=$(tree_list "$HE/.agents")
LINKS_E=$(links_list "$HE")
if MNEMOSYNE_CUTOVER_FAIL_AFTER_FIRST_MV=1 HOME="$HE" "$ROOT/cutover.sh" --source "$SRC" --skip-claude-check > "$TMP/e.out" 2>&1; then fail 'cutover ignored the test hook'; else pass 'cutover stopped after the first mv'; fi
check '~/.agents is missing after the first mv' test ! -e "$HE/.agents"
META_E=$(ls -d "$HE"/.agents-cutover-* | head -1)
check 'swapping marker written' test -e "$META_E/swapping"
check 'no swapped marker' test ! -e "$META_E/swapped"
HOME="$HE" "$META_E/rollback.sh" "$META_E" > "$TMP/e-rb.out" 2>&1 || { fail 'rollback after the failed second mv failed'; tail -20 "$TMP/e-rb.out"; }
same 'rollback restored ~/.agents' "$OLD_E" "$(tree_list "$HE/.agents")"
same 'rollback restored the old links' "$LINKS_E" "$(links_list "$HE")"

echo '== dirty kb/private aborts with nothing changed'
HB="$TMP/homeB"; build_world "$HB" "$TMP/dotB"
echo 'edit' >> "$HB/.agents/kb/private/rules/ask-before-rotating-the-demo-key-v9.md"
beforeB=$(tree_list "$HB")
if HOME="$HB" "$ROOT/cutover.sh" --source "$SRC" --skip-claude-check > "$TMP/b.out" 2>&1; then fail 'cutover ran with a dirty private store'; else pass 'cutover aborted'; fi
check 'abort names the uncommitted changes' grep -q 'uncommitted changes' "$TMP/b.out"
same 'nothing changed' "$beforeB" "$(tree_list "$HB")"
check 'no meta dir' bash -c "! ls -d '$HB'/.agents-cutover-* >/dev/null 2>&1"

echo '== headless claude check (stub claude)'
STUB="$TMP/stub"; mkdir -p "$STUB"
cat > "$STUB/claude" <<'EOF'
#!/usr/bin/env bash
# stand-in for the claude CLI: the "hook" appends the command from the prompt to the command log
prompt="$2"
echo "stamp: echo ${prompt##* }" >> "$HOME/.claude/command-log.txt"
echo "${prompt##* }"
EOF
chmod +x "$STUB/claude"
HC="$TMP/homeC"; build_world "$HC" "$TMP/dotC"
PATH="$STUB:$PATH" HOME="$HC" "$ROOT/cutover.sh" --source "$SRC" > "$TMP/c.out" 2>&1 || { fail 'cutover with the claude check failed'; tail -20 "$TMP/c.out"; }
check 'claude check saw the hook marker' grep -q 'headless claude fired the PostToolUse Bash hook' "$TMP/c.out"

echo '== a failed verify prints the rollback command and exits non-zero'
cat > "$STUB/claude" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
HD="$TMP/homeD"; build_world "$HD" "$TMP/dotD"
OLD_D=$(tree_list "$HD/.agents")
LINKS_D=$(links_list "$HD")
if PATH="$STUB:$PATH" HOME="$HD" "$ROOT/cutover.sh" --source "$SRC" > "$TMP/d.out" 2>&1; then fail 'cutover passed with a silent claude'; else pass 'cutover exited non-zero'; fi
check 'failure printed the rollback command' grep -q 'rollback.sh' "$TMP/d.out"
check 'failure did not roll back by itself' test -e "$HD/.agents/.git"
META_D=$(ls -d "$HD"/.agents-cutover-* | head -1)
HOME="$HD" "$META_D/rollback.sh" "$META_D" > "$TMP/d-rb.out" 2>&1 || fail 'rollback after a failed verify failed'
same 'rollback restored the old tree' "$OLD_D" "$(tree_list "$HD/.agents")"
same 'rollback restored the old links' "$LINKS_D" "$(links_list "$HD")"

echo "Passed: $PASS, Failed: $FAIL"
[[ "$FAIL" -eq 0 ]]
