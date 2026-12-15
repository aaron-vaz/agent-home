# kb/learn

Per-machine search over past agent session transcripts. Usage, schema and the reader contract: [README.md](README.md). Task steps: [docs/runbooks.md#search-past-sessions](../../docs/runbooks.md#search-past-sessions), [docs/runbooks.md#add-a-transcript-reader-for-a-harness](../../docs/runbooks.md#add-a-transcript-reader-for-a-harness).

## Entry points

| File | Role |
|------|------|
| `kb/kb-learn` | Wrapper. Runs `python3 -I kb/learn/cli.py`. `KB_LEARN_PYTHON` picks the interpreter, `KB_LEARN_STATE` the state dir |
| `kb/learn/cli.py` | Subcommands `index`, `search`, `show`, `status`; config; exit codes |
| `kb/learn/index.py` | SQLite FTS5 schema, incremental indexing |
| `kb/learn/normalize.py` | Turn schema, text cap, ANSI and control character cleaning |
| `kb/learn/readers/<harness>.py` | One reader per harness (`claude.py`) |

## Tests

`bash kb/test-learn.sh` runs the unit tests and the end-to-end CLI checks, once for `python3` and once for `/usr/bin/python3` when it differs. It uses a fake HOME, state dir and transcripts root.

## Traps

- Run as `python3 -I`. Under `-I` the script dir is not on `sys.path`, so `cli.py` inserts its own dir before local imports. Tests do the same. `readers/__init__.py` must exist.
- Stay compatible with Python 3.9 (macOS `/usr/bin/python3`): standard library only, `from __future__ import annotations` in each module, no `match`, no `X | Y` in `isinstance`, no `zip(strict=)`.
- Fail closed on an unknown schema: a file over 10 KB with no user or assistant record is `unreadable`, and `index` exits 2 and lists it. A silent skip would hide a changed transcript format.
- `origin` comes from harness fields, not from text: `origin.kind` first, `turnOrigin` and `promptSource` only as fallbacks (`turnOrigin` is turn-level and `promptSource: sdk` is mixed). Re-measure the field counts when Claude Code changes its transcript format; the schema version in `index.py` must change with any turn column, and `index` then rebuilds by itself.
- Output is private. Never paste `search` or `show` output into public content (commits, PRs, docs, issues, KB entries in `kb/entries`).
- The state dir stays outside this repo (mode 700, the db 600). The CLI refuses a path inside the repo, because the index holds private text.
- Fixtures are invented and built from split strings where a literal could match a leak pattern ([kb/leakcheck/AGENTS.md](../leakcheck/AGENTS.md), "Traps"). Never copy real transcript text.
- The config `~/.config/agent-home/learn.json` is strict: only `harness` and `transcripts_root`; an unknown key, a duplicate key, `NaN` or an unknown harness exits 2. A typo must not change what gets indexed.
- Exit codes: 0 ok or no results, 1 usage error or unknown or ambiguous session, 2 config, FTS5, state dir, index or unreadable-transcript error.
