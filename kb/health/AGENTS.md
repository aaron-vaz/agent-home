# kb/health

The Mnemosyne health monitor: one data module, three outputs (text and JSON for `kb/mnemosyne status`, a cached one-line notice for the SessionStart hook, a self-contained HTML report). Usage and task steps: [docs/runbooks.md#check-mnemosyne-health](../../docs/runbooks.md#check-mnemosyne-health), [docs/runbooks.md#read-or-reset-the-events-log](../../docs/runbooks.md#read-or-reset-the-events-log).

The package is `kb/health/`, not `kb/mnemosyne/`, because the file `kb/mnemosyne` is the CLI wrapper and cannot share a name with a directory.

## Entry points

| File | Role |
|------|------|
| `kb/mnemosyne` | Wrapper. Runs `python3 -I -B kb/health/cli.py`. `KB_HEALTH_PYTHON` picks the interpreter |
| `kb/health/health.py` | The data: threshold constants, `REASON_TEXT`, the card functions, `collect`, snapshot read and write, `format_line`, `format_text` |
| `kb/health/cli.py` | Subcommands `status` (`--json`, `--check`, `--line`), `snapshot` (`--if-stale`; also writes `report.html`, best effort, from the snapshot it just wrote), `selftest`, `report` (`--open`) |
| `kb/health/html.py` | `render(snapshot)`: the HTML report, nothing else |
| `kb/health/tests/` | `test_health.py`, `test_cli.py`, `test_html.py` |
| `kb/test-mnemosyne.sh` | Runs the three test modules once per interpreter, with a before and after check of the real monitor dir |
| `adapters/claude/hooks/mnemosyne-poke.sh` | SessionStart hook: prints `status --line`, starts `snapshot --if-stale` detached. Test: `adapters/claude/tests/mnemosyne-poke-mechanical.sh` |

## Traps

- Import rule: put only the `kb` dir on `sys.path`, never `kb/health`. The package holds a module named `health`, so `import health` would resolve to the module. `cli.py` and every test do `from health import health`.
- Python 3.9, standard library only, run under `-I -B` (no bytecode in the clone).

## Invariants

- No socket and no network call anywhere: the monitor must work offline and cannot leak.
- The snapshot (`health.json`) holds counts, levels and fixed reason codes only: it is read by the hook and the report, so no slug, query, path, project name or exception text may enter it.
- The HTML has no script, no external URL (no `src`, no `href`, no `http://`, no `url=`), every value escaped by `html.esc` (hand-rolled so a script run from kb/health cannot pick up the stdlib `html` module by accident), and the file is mode 600: it opens from disk and must not run or fetch anything. The one `<meta http-equiv="refresh" content="300">` has no URL, so an open tab only re-reads the same file (`REFRESH_SECONDS` in `html.py`).
- Every subprocess uses a fixed argv, no shell, stdin `/dev/null` and a timeout: a stuck tool must not hang the monitor, and no input reaches a shell.
- Each card runs in its own `try`. A failure gives level `bad` with the code `card-error`, never the exception text: one broken check must not hide the others, and text can carry private data.
- Usage figures come only through `kb_events.usage_only`: monitor and hook rows would otherwise count as use.
- `semantic` and `hybrid` search rows count in `searches` but not in hit or miss: their rows carry no hit count.
- `repush` rows (rules pushed again after a compaction) are counted apart and never enter the session or late rates: they would skew the push budgets.
- An optional part that is not set up (no private store, no semantic venv, no reviewer token, no scheduler) is `neutral`, not a problem.
- Thresholds are named constants at the top of `health.py` (`REVIEWER_WARN_HOURS`, `SESSION_PUSH_BUDGET_MS`, `SNAPSHOT_MAX_AGE_S` and so on): change one there, never inline.
- `status --line` reads the cache only and runs no subprocess: it runs in the SessionStart path and must stay fast.
- The monitor dir must stay outside the clone: it holds the events log and the snapshot.

## Add a card

1. Add the id to `CARD_ORDER` and a title to `TITLES` in `health.py`.
2. Write `card_<name>(ctx)` returning `(level, reasons, figures)`. Use only fixed reason codes and integer or fixed-enum figures.
3. Add each new code and its sentence to `REASON_TEXT`.
4. Add the function to the `functions` tuple in `collect`, in the same position as its id in `CARD_ORDER` (they are zipped), so `run_card` wraps it.
5. Add tests in `tests/test_health.py` with fakes.
6. Update the card list in [docs/runbooks.md#check-mnemosyne-health](../../docs/runbooks.md#check-mnemosyne-health).

## Tests

`bash kb/test-mnemosyne.sh` runs the unit tests once for `python3` and once for `/usr/bin/python3` when it differs. The hook has its own mechanical test: `bash adapters/claude/tests/mnemosyne-poke-mechanical.sh`.

Tests never touch the real state dir: they set `HOME`, `XDG_STATE_HOME` and `KB_EVENTS_LOG` to a temp dir, and the script checks that the real monitor dir is unchanged. Tools are replaced by fakes through `KB_HEALTH_KB_LEARN` (the `kb-learn` wrapper), `KB_HEALTH_AUDIT` (`audit-kb.sh`), `KB_HEALTH_SESSION_HOOK` (the session hook for the selftest) and `KB_HEALTH_ROOT` (a fake clone with its own `hooks.json` and scripts). `git`, `open` and `xdg-open` are fakes first on `PATH`. The launchd and systemd branches are covered by fake `kb-learn schedule status` output; health.py never calls `launchctl` or `systemctl` itself.
