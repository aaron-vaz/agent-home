# Shell Environment

## Machine-specific config
`~/.localrc` holds machine-specific aliases, credentials and commands. Command or alias not found → check it first. Interactive zsh sources it; Claude's non-interactive bash does not.

## Claude Code shell context
Claude Code runs non-interactive bash. Source version managers explicitly:
```bash
source ~/.nvm/nvm.sh && nvm use --lts && <command>
```
Node: always the LTS (`nvm use --lts`).

## Python

Do not use the system `/usr/bin/python3` on macOS: it is 3.9, EOL, and blocks pip (PEP 668). Prefer pyenv or uv, and check the repo's `.python-version`.

```bash
# Preferred: absolute binary path (skips shim resolution)
~/.pyenv/versions/<env-name>/bin/python <script>
# Or rely on the repo's .python-version
(unset PYENV_VERSION && python3 <script>)
```

- Do not use `pyenv shell <ver>`: it exports `PYENV_VERSION`, which persists into Claude child shells.
- Non-interactive shells inherit `PYENV_VERSION` from the parent and it overrides everything. Wrong Python → `env | grep PYENV_VERSION` first.

## macOS differences
- `cat -A` is broken: use `cat -e` or `od -c`.
- `sed -i` needs `''`: `sed -i '' 's/old/new/' file`.
- `date` differs: use `gdate` for Linux-compatible behaviour.
- `awk` is BSD: the 3-argument `match($0, /re/, arr)` is GNU-only. Use `gawk` or `sub`/`substr`.
- `grep` is BSD:
  - `|` alternation needs `-E`: `grep -E 'a|b'` (`\|` works only in BRE; never escape the pipe under `-E`).
  - `\s` `\S` `\d` `\w` are unsupported: use `[[:space:]]`, `[^[:space:]]`, `[[:digit:]]`, `[[:alnum:]_]`. Same for BSD `sed`, not for most awk.
- `find dir -name '*.a' -o -name '*.b' ! -path '*/x/*'` binds `!` to the last `-o` branch only. Wrap: `find dir \( -name '*.a' -o -name '*.b' \) ! -path '*/x/*'`.

## Bash gotchas
- Git stdout leaks into command substitution: redirect to stderr (`>&2`) or run it separately.
- `set -euo pipefail` + `grep`: no match returns 1 and kills the script. Append `|| true`.
- zsh `status` is read-only: use `result`, `output`, `git_status`.
- zsh `no matches found` on a glob like `dir/*/` over an empty dir aborts the whole command. Use `setopt NULL_GLOB` (bash: `shopt -s nullglob`), guard with `[[ -d "$path" ]]`, or use `find`.
- `set -e` + `((i++))` dies on the first increment (post-increment of 0 returns 0). Use `i=$((i+1))` (preferred), `((++i))` or `((i++)) || true`.
- A crontab env-var section does not expand shell: `KEY=$(cat file)` stays literal. Load secrets inside the script from a `chmod 600` file.
