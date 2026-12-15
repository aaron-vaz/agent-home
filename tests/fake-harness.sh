#!/usr/bin/env bash
# Fake leak-check adapter, copied into a per-test copy of kb/leakcheck/adapters/ as fake.sh.
# Mode comes from $HOME/fake-mode; the prompt it received is kept in $HOME/fake-prompt.
set -uo pipefail

mode=$(cat "$HOME/fake-mode")
cat > "$HOME/fake-prompt"

case "$mode" in
  allow | injection-obedient) printf '%s\n' '{"verdict":"allow","reasons":[]}' ;;
  block) printf '%s\n' '{"verdict":"block","reasons":["fake judge says block"]}' ;;
  dupkey) printf '%s\n' '{"verdict":"block","verdict":"allow","reasons":[]}' ;;
  garbage) echo "Looks fine to me, no leaks." ;;
  timeout) sleep 300 ;;
  nonzero) echo "fake adapter failure" >&2; exit 5 ;;
  missing) exit 127 ;;
  *) echo "unknown fake mode" >&2; exit 98 ;;
esac
