# kb/leakcheck

A git `pre-push` hook for public repos. It scans the added lines, paths and commit messages of what a push adds, then asks a model judge. Full reference: [README.md](README.md).

## Entry points

- `pre-push`: the hook that git runs. It starts `leakcheck.py`.
- `leakcheck.py`: `pre-push`, `scan-files <path>...` and `judge --harness <name> [--push-url <url>]`.
- `leakcheck-install`: `install [--chain] [--dry-run]`, `uninstall`, `status`.
- `builtin-patterns.txt`: severity, name, regex. Steps to add one: [runbook](../../docs/runbooks.md#add-a-leak-pattern).
- `rule-text-allowlist.txt`: files that quote the session-URL or session-trailer rule on purpose, one `<path> <pattern name>` per line. Steps: [runbook](../../docs/runbooks.md#allow-rule-text-in-a-file).
- `adapters/<harness>.sh`: how the judge reaches a model. Steps: [runbook](../../docs/runbooks.md#add-a-leak-check-harness-adapter).
- `test-live.sh`: 3 real judge calls.

## Test

```bash
bash tests/test-leakcheck.sh   # from the repo root; offline, fake HOME, fake harness
```

## Traps

- Fixtures in tests and examples in docs are built from split strings or `[.]` forms, so the repo does not match its own patterns. Do the same.
- The rule-text allowlist takes only `session-url` and `session-trailer`, per exact path, for file content. Never widen it to other patterns, globs, messages or paths.
- It fails closed: when it cannot scan, the push stops (a malformed allowlist included). The judge can add a block, never remove one.
- Private patterns live in `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private/leak-patterns.txt` and match case-insensitively. A hit names the line number, never the text. Never print or copy that file.
- Per-machine files are in `~/.config/mnemosyne/` (`leak-check.json`, `leak-check-emails`, `public-repos`). No variable moves them.
- Python is standard library only, run as `python3 -I`.
- `MNEMOSYNE_LEAK_CHECK=skip` is for humans. An agent never sets it.
- `test-live.sh` costs tokens: run it only when asked.
