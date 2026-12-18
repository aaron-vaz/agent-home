#!/usr/bin/env bash
# Checks that links, anchors and backticked repo paths in the repo docs resolve, and that the checker catches broken ones.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
CHECKER="$ROOT/tests/check_docs.py"
PASS=0
FAIL=0

pass () { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail () { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# Runs the checker on one fixture file; sets OUT and RC.
run_checker () {
  RC=0
  OUT=$(python3 -I "$CHECKER" "$1" 2>&1) || RC=$?
}

assert_caught () {
  local label=$1 fixture=$2 expected=$3
  run_checker "$fixture"
  if [[ "$RC" -eq 1 && "$OUT" == *"$expected"* ]]; then
    pass "$label"
  else
    fail "$label (rc=$RC, output: $OUT)"
  fi
}

printf '# Target\n\n## Real heading\n\n```\n# Fenced heading\n```\n' > "$TMP/target.md"

printf 'See [gone](missing.md).\n' > "$TMP/broken-link.md"
assert_caught 'a broken link is caught' "$TMP/broken-link.md" 'broken-link: missing.md'

printf 'See [x](target.md#no-such-heading).\n' > "$TMP/bad-anchor.md"
assert_caught 'a bad anchor is caught' "$TMP/bad-anchor.md" 'bad-anchor: target.md#no-such-heading'

printf 'See [x](target.md#fenced-heading).\n' > "$TMP/fenced-anchor.md"
assert_caught 'a heading inside a code fence is not an anchor' "$TMP/fenced-anchor.md" 'bad-anchor: target.md#fenced-heading'

printf 'Run `tests/no-such-script.sh` first.\n' > "$TMP/missing-path.md"
assert_caught 'a missing backticked repo path is caught' "$TMP/missing-path.md" 'missing-path: tests/no-such-script.sh'

printf 'Run `~/.config/mnemosyne/home/tests/no-such-script.sh` first.\n' > "$TMP/missing-home-path.md"
assert_caught 'a missing path under the stable symlink is caught' "$TMP/missing-home-path.md" 'missing-path: ~/.config/mnemosyne/home/tests/no-such-script.sh'

printf 'Run `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/tests/no-such-script.sh` first.\n' > "$TMP/missing-var-path.md"
assert_caught 'a missing MNEMOSYNE_HOME-form path is caught' "$TMP/missing-var-path.md" 'missing-path: ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/tests/no-such-script.sh'

printf 'Run `${MNEMOSYNE_HOME:-~/.config/mnemosyne/home}/tests/no-such-script.sh` first.\n' > "$TMP/missing-tilde-path.md"
assert_caught 'a missing MNEMOSYNE_HOME tilde-form path is caught' "$TMP/missing-tilde-path.md" 'missing-path: ${MNEMOSYNE_HOME:-~/.config/mnemosyne/home}/tests/no-such-script.sh'

printf 'Run `~/.config/agent-home/home/tests/no-such-script.sh` first.\n' > "$TMP/missing-legacy-path.md" # legacy agent-home
assert_caught 'a missing legacy stable-path is still caught' "$TMP/missing-legacy-path.md" 'missing-path: ~/.config/agent-home/home/tests/no-such-script.sh' # legacy agent-home

printf 'Run `${AGENT_HOME:-$HOME/.config/agent-home/home}/tests/no-such-script.sh` first.\n' > "$TMP/missing-legacy-var-path.md" # legacy agent-home
assert_caught 'a missing legacy AGENT_HOME-form path is still caught' "$TMP/missing-legacy-var-path.md" 'missing-path: ${AGENT_HOME:-$HOME/.config/agent-home/home}/tests/no-such-script.sh' # legacy agent-home

cat > "$TMP/good.md" <<'EOF'
# Good doc

See [target](target.md#real-heading), [self](#good-doc) and [web](https://example.invalid/x).

Paths: `tests/check_docs.py`, `~/.config/mnemosyne/home/tests/check_docs.py`, `origin/main`, `./gradlew`,
`${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/tests/check_docs.py`, `${MNEMOSYNE_HOME:-~/.config/mnemosyne/home}/tests/check_docs.py`, `kb/private/note.md`, `tests/<name>.sh`, `tests/*.sh`.

```
[fenced](nowhere.md) and `tests/not-checked.sh`
```
EOF
run_checker "$TMP/good.md"
if [[ "$RC" -eq 0 && -z "$OUT" ]]; then
  pass 'a good doc passes'
else
  fail "a good doc passes (rc=$RC, output: $OUT)"
fi

RC=0
OUT=$(python3 -I "$CHECKER" 2>&1) || RC=$?
if [[ "$RC" -eq 0 ]]; then
  pass 'the repo doc set has no broken links, anchors or paths'
else
  fail 'the repo doc set has broken links, anchors or paths'
  echo "$OUT" | sed 's/^/    /'
fi

echo "Passed: $PASS, Failed: $FAIL"
[[ "$FAIL" -eq 0 ]]
