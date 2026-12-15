# kb/learn

Per-machine search over past agent session transcripts, and a model reviewer that stages KB entry proposals. Usage, schema, reviewer, review commands and the reader contract: [README.md](README.md). Task steps: [docs/runbooks.md#search-past-sessions](../../docs/runbooks.md#search-past-sessions), [docs/runbooks.md#review-a-session-and-read-proposals](../../docs/runbooks.md#review-a-session-and-read-proposals), [docs/runbooks.md#add-a-transcript-reader-for-a-harness](../../docs/runbooks.md#add-a-transcript-reader-for-a-harness).

## Entry points

| File | Role |
|------|------|
| `kb/kb-learn` | Wrapper. Runs `python3 -I kb/learn/cli.py`. `KB_LEARN_PYTHON` picks the interpreter, `KB_LEARN_STATE` the state dir |
| `kb/learn/cli.py` | Subcommands `index`, `search`, `show`, `propose`, `review`, `status`; config; exit codes |
| `kb/learn/review.py` | Reviewer: input builder, runner, schema check, evidence check, dedupe, leak scan, staging |
| `kb/learn/decide.py` | Review commands: staged-file validation, list, show, accept (new entry, append-only update, public gate), reject |
| `kb/learn/index.py` | SQLite FTS5 schema, incremental indexing |
| `kb/learn/normalize.py` | Turn schema, text cap, ANSI and control character cleaning |
| `kb/learn/readers/<harness>.py` | One reader per harness (`claude.py`) |

## Tests

`bash kb/test-learn.sh` runs the unit tests (`tests/test_learn.py`, `tests/test_review.py`, `tests/test_decide.py`) and the end-to-end CLI checks (the reviewer ones use a fake `claude` first on PATH, a fake token file and a temp KB), once for `python3` and once for `/usr/bin/python3` when it differs. It uses a fake HOME, state dir and transcripts root.

## Traps

- Run as `python3 -I`. Under `-I` the script dir is not on `sys.path`, so `cli.py` inserts its own dir before local imports. Tests do the same. `readers/__init__.py` must exist.
- Stay compatible with Python 3.9 (macOS `/usr/bin/python3`): standard library only, `from __future__ import annotations` in each module, no `match`, no `X | Y` in `isinstance`, no `zip(strict=)`.
- Fail closed on an unknown schema: a file over 10 KB with no user or assistant record is `unreadable`, and `index` exits 2 and lists it. A silent skip would hide a changed transcript format.
- `origin` comes from harness fields, not from text: `origin.kind` first, `turnOrigin` and `promptSource` only as fallbacks (`turnOrigin` is turn-level and `promptSource: sdk` is mixed). Re-measure the field counts when Claude Code changes its transcript format; the schema version in `index.py` must change with any turn column, and `index` then rebuilds by itself.
- Output is private. Never paste `search` or `show` output into public content (commits, PRs, docs, issues, KB entries in `kb/entries`).
- The state dir stays outside this repo (mode 700, the db 600). The CLI refuses a path inside the repo, because the index holds private text.
- Fixtures are invented and built from split strings where a literal could match a leak pattern ([kb/leakcheck/AGENTS.md](../leakcheck/AGENTS.md), "Traps"). Never copy real transcript text.
- The config `~/.config/agent-home/learn.json` is strict: only `harness`, `transcripts_root`, `model`, `max_input_chars`, `min_human_turns` and `existing_rules_chars`; an unknown key, a duplicate key, `NaN` or an unknown harness exits 2. A typo must not change what gets indexed.
- The reviewer treats the transcript as hostile. The model has no tools and its output is data: it is schema-checked, never executed, never interpolated into a shell, and never used in a path (staging files are numbered; the session id must match `[A-Za-z0-9][A-Za-z0-9_.-]{0,127}` without `..`). Do not loosen the schema to "be lenient": a structural failure must write nothing.
- Quote verification is the only link between a proposal and what the person said. Keep it against the stored turn text (the `shown` map), human turns only, with a minimum quote length (an empty quote is a substring of everything). The minimum is 5 words and 25 characters. Removing it, or the leak flag, must fail a test.
- The leak flag is a best-effort filter, not proof of a clean text: the patterns match plain text, so schema rejects invisible and separator characters (Cf, Cs, Co, Zl, Zp) and the flag fails closed on any non-ASCII text after NFKC. A missing private patterns file flags every proposal (`no-private-patterns`) and `propose` warns once. The human confirms any public store.
- `propose` holds an exclusive `flock` on `<state>/.review.lock` for the whole check, run, stage and record sequence; a second run exits 2 ("another review is running"). Keep the already-reviewed check before the `min_human_turns` skip, or a raised threshold overwrites a reviewed record. `MIN_MAX_INPUT_CHARS` is 20000 and the first turn is always kept.
- The EXISTING RULES block sends the description of every live feedback entry, private ones included, to the model (same trust as the private transcript). Its text is untrusted data: one line, cleaned, capped, in random delimiters. A model-claimed `existing_slug` is verified against the live entries in code (`mark_dedupe`), never trusted; the word-overlap dedupe (`DUP_OVERLAP`) is a deterministic backstop for a duplicate under another slug. Removing either must fail a test. Do not put session-specific wording in `SYSTEM_PROMPT`: it must describe the behaviour, not one session.
- The stock `leakcheck.Scanner` prints matched text to stderr: use the quiet subclass in `review.make_leak_scanner`, never the stock `note`.
- The runner takes its token from the eval token file only and refuses a file open to group or other. Never fall back to the keychain or to an inherited token variable, never add an environment variable that selects another runner (a code-execution seam), and validate `model` before it reaches argv (a value starting with `-` would become a flag).
- `reviewed.json` and the staging folder are private (700/600, state dir). Fixture proposals and quotes in tests are invented; build any leak-pattern literal from split strings.
- `review accept` is the only write path from a proposal to the KB. Never add another one (a flag, an env variable, a helper that writes entries from staged text). A staged file is untrusted data even after `propose` validated it, because a person or a process can edit it: `decide.validate_staged` checks it again on every read, and a path comes only from the validated slug.
- Public needs a terminal. `decide.require_tty` checks stdin and stdout, the slug is typed on it, and there is no skip flag. Do not add one, and do not make a test or a script type the answer without a pty. The leak flag in the staged file is not trusted for public: `decide.public_checks` scans the final text again. Removing the terminal check or the fresh scan must fail a test.
- An update appends and nothing else. `decide.check_append_only` compares the file with what was read and the new bytes with old plus addition; keep it before the `os.replace`. The entry is found by the KB scan from `existing_slug`, never from a path in the proposal, and a private proposal text is never appended to a public entry.
- `decide.check_inside` is the path check for every write: no symlink below the store root and `realpath` equal to the expected path. Keep `rules/` and entry symlinks refused; removing the check must fail a test.
- `reject` records the slug and the description hash so `propose` does not bring the idea back (`review.drop_rejected`, reason `rejected_before`). `decisions.json` and `rejected.json` are strict (exact keys, string values); a hand edit that changes the shape exits 2.
- Exit codes: 0 ok or no results, 1 usage error or unknown or ambiguous session or proposal id, 2 refusal (accept) or invalid staged file (review), config, FTS5, state dir, index, unreadable-transcript, runner, schema, `reviewed.json`, file system, SQLite or value error, or another review holding the lock. `cmd_propose` maps `OSError`, `sqlite3.Error` and `ValueError` (so `UnicodeError`) to one line and exit 2, never a traceback.
