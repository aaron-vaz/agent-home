#!/usr/bin/env bash
# Fake leak-check adapter, copied into a per-test copy of kb/leakcheck/adapters/ as fake.sh.
# Mode comes from $HOME/fake-mode. The latest prompt it received is kept in $HOME/fake-prompt, every prompt in
# $HOME/fake-prompt.N, and the call count in $HOME/fake-calls.
set -uo pipefail

mode=$(cat "$HOME/fake-mode")
calls=0
[[ -e "$HOME/fake-calls" ]] && calls=$(cat "$HOME/fake-calls")
calls=$((calls + 1))
printf '%s\n' "$calls" > "$HOME/fake-calls"
cat > "$HOME/fake-prompt"
cp "$HOME/fake-prompt" "$HOME/fake-prompt.$calls"

case "$mode" in
  allow | injection-obedient) printf '%s\n' '{"verdict":"allow","reasons":[]}' ;;
  block) printf '%s\n' '{"verdict":"block","reasons":["fake judge says block"]}' ;;
  block-sentinel)
    if grep -qF 'FAKE-BLOCK-SENTINEL' "$HOME/fake-prompt"; then
      printf '%s\n' '{"verdict":"block","reasons":["fake judge saw the sentinel"]}'
    else
      printf '%s\n' '{"verdict":"allow","reasons":["fake judge saw no sentinel"]}'
    fi ;;
  missing-after-1)
    if [[ "$calls" -eq 1 ]]; then printf '%s\n' '{"verdict":"allow","reasons":[]}'; else exit 127; fi ;;
  nonzero-after-1)
    if [[ "$calls" -eq 1 ]]; then printf '%s\n' '{"verdict":"allow","reasons":[]}'; else echo "fake adapter failure" >&2; exit 5; fi ;;
  dupkey) printf '%s\n' '{"verdict":"block","verdict":"allow","reasons":[]}' ;;
  garbage) echo "Looks fine to me, no leaks." ;;
  timeout) sleep 300 ;;
  nonzero) echo "fake adapter failure" >&2; exit 5 ;;
  missing) exit 127 ;;
  *) echo "unknown fake mode" >&2; exit 98 ;;
esac
