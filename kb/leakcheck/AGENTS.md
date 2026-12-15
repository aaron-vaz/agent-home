# kb/leakcheck

A git `pre-push` hook for public repos. It scans the added lines, paths and commit messages of what a push adds, then asks a model judge. Full reference: [README.md](README.md).

## Entry points

- `pre-push`: the hook that git runs. It starts `leakcheck.py`.
- `leakcheck.py`: `pre-push`, `scan-files <path>...` and `judge --harness <name>`.
- `leakcheck-install`: `install [--chain] [--dry-run]`, `uninstall`, `status`.
- `builtin-patterns.txt`: severity, name, regex. Steps to add one: [runbook](../../docs/runbooks.md#add-a-leak-pattern).
- `adapters/<harness>.sh`: how the judge reaches a model. Steps: [runbook](../../docs/runbooks.md#add-a-leak-check-harness-adapter).
- `test-live.sh`: 3 real judge calls.

## Test

```bash
bash tests/test-leakcheck.sh   # from the repo root; offline, fake HOME, fake harness
```

## Traps

- Fixtures in tests and examples in docs are built from split strings or `[.]` forms, so the repo does not match its own patterns. Do the same.
- It fails closed: when it cannot scan, the push stops. The judge can add a block, never remove one.
- Private patterns live in `~/.agents/kb/private/leak-patterns.txt`. A hit names the line number, never the text. Never print or copy that file.
- Per-machine files are in `~/.config/agent-home/` (`leak-check.json`, `leak-check-emails`, `public-repos`). No variable moves them.
- Python is standard library only, run as `python3 -I`.
- `AGENT_HOME_LEAK_CHECK=skip` is for humans. An agent never sets it.
- `test-live.sh` costs tokens: run it only when asked.
