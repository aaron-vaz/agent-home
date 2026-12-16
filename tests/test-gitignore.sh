#!/usr/bin/env bash
# Asserts the ignore rules keep private and generated files out of the repo.

set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
PASS=0
FAIL=0

pass () { PASS=$((PASS + 1)); echo "  PASS: $1"; }
fail () { FAIL=$((FAIL + 1)); echo "  FAIL: $1"; }

assert_ignored () {
  if git -C "$ROOT" check-ignore -q "$1"; then pass "$1 is ignored"; else fail "$1 should be ignored"; fi
}
assert_tracked_ok () {
  if git -C "$ROOT" check-ignore -q "$1"; then fail "$1 should not be ignored"; else pass "$1 is not ignored"; fi
}

for p in kb/private kb/private/ kb/private/x.md kb/private.adopt.AbC123 kb/private.adopt.AbC123/rules/x.md kb/index.tsv kb/usage.log kb/action-routes.local.json \
         skills/aws-foo/SKILL.md skills/synced/x; do
  assert_ignored "$p"
done
for p in skills/rex/SKILL.md kb/search-kb.sh; do
  assert_tracked_ok "$p"
done

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
git -C "$TMP" init -q
cp "$ROOT/.gitignore" "$TMP/.gitignore"
mkdir -p "$TMP/kb/private"
cp "$ROOT/kb/.gitignore" "$TMP/kb/.gitignore"
git -C "$TMP/kb/private" init -q
echo x > "$TMP/kb/private/x.md"
git -C "$TMP/kb/private" add x.md
git -C "$TMP/kb/private" -c user.name=t -c user.email=t@example.invalid commit -q -m init
git -C "$TMP" add -A
if git -C "$TMP" ls-files -s | grep -q '^160000'; then
  fail 'git add -A staged a gitlink for kb/private'
else
  pass 'git add -A stages no gitlink'
fi

echo "Passed: $PASS, Failed: $FAIL"
[[ "$FAIL" -eq 0 ]]
