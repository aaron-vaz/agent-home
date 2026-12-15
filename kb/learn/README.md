# kb/learn

Per-machine recall over past agent session transcripts. Search output is private by nature: never put it in public content.

## Usage

```bash
kb/kb-learn index [--full]
kb/kb-learn search QUERY [--project TEXT] [--since YYYY-MM-DD] [--role user|assistant] [--include-machine] [--limit N] [--json]
kb/kb-learn show SESSION_PREFIX [--turn N] [--context N]
kb/kb-learn propose SESSION_PREFIX [--model M] [--dry-run] [--force] [--json]
kb/kb-learn status
```

- `index` reads only files whose size or mtime changed, drops turns of deleted files, and prints counts. `--full` rebuilds everything. After a schema change (the version is stored in `meta`), `index` rebuilds the whole index by itself and says so on stderr; `search`, `show` and `status` exit 2 with "run 'kb-learn index'" until then.
- `search` takes plain words. Every word is quoted for FTS5, so `OR`, `NEAR(`, `*`, `text:` and stray quotes are text, not syntax. A quoted phrase matches as a phrase. `--project` is a substring of the recorded cwd. `--limit` defaults to 10. By default a hit is an assistant turn or a user turn the person wrote (`origin` human), so `--role user` means human turns. `--include-machine` adds user turns the harness or an agent wrote (subagent reports, task notifications, headless prompts, command output); they print as `user (machine)`.
- `show` takes a session id prefix. `--turn N` prints turns N-C to N+C (`--context`, default 2). When files share one session id, the counts treat them as one session and `show` prints each file's turns under a `== <path>` line.
- `status` prints the counts and, for user turns, `user_human`, `user_machine` and `user_unmarked` (turns no harness field decided), then `proposals_pending`, `sessions_reviewed` and `sessions_skipped` (these three work without an index).
- `propose` reviews one indexed session with a headless model and stages KB entry proposals (see "Reviewer"). `--dry-run` prints the user message (the transcript text only, not the system prompt `review.SYSTEM_PROMPT`; the delimiters are random for each call, so two dry runs differ there) and calls nothing; `--force` reviews a session again; `--json` prints the result counts as JSON. `--model` must match `[a-z0-9][a-z0-9._-]*` (usage error otherwise).
- Exit codes: 0 ok or no results, 1 usage error or unknown or ambiguous session, 2 config, FTS5, state dir, index or unreadable-transcript error, and for `propose` a runner, schema, `reviewed.json`, file system (`OSError`), SQLite or value error (one line, nothing recorded) or "another review is running".

## State and config

- State dir: `$KB_LEARN_STATE`, else `$XDG_STATE_HOME/agent-home/learn`, else `~/.local/state/agent-home/learn`. Mode 700, with `index.db` at 600. A path inside this repo (including a symlink or a differently cased path into it) is refused, and so is an existing state dir with group or other permissions (`chmod 700` it). `index --full` also replaces a corrupt `index.db`; `search --json` prints `[]` when nothing matches.
- Transcripts default to `~/.claude/projects/*/*.jsonl`.
- Config `~/.config/agent-home/learn.json` is optional. Keys: `harness` (a name with a `readers/<name>.py`, default `claude`), `transcripts_root` (a path), `model` (reviewer model or alias, default `sonnet`), `max_input_chars` (integer 20000 to 400000, default 60000), `min_human_turns` (integer 1 to 1000, default 3) and `existing_rules_chars` (integer 0 to 50000, default 20000, about 15000 for 66 rules; 0 turns the EXISTING RULES block off). Anything else is an error.
- `KB_LEARN_PYTHON` picks the interpreter used by `kb/kb-learn`. It needs SQLite with FTS5.

## Reviewer

`propose` sends one session to `claude -p` and stages what comes back. Nothing it stages is a KB entry: a person reads the proposals and writes the entries ([runbook](../../docs/runbooks.md#review-a-session-and-read-proposals)).

- **Input** (`review.build_input`): the session's human user turns and assistant turns with text, machine user turns excluded. Turns are numbered by ordinal (`[turn N] human:`), not by `idx`, because `idx` restarts for each file and one session id can span files. A human turn is cut at 8000 characters and an assistant turn at 2000 (a marker shows the cut). When the body is over `max_input_chars`, whole turns are dropped from the middle (head and tail kept, a marker says how many). The first turn is always kept, cut to fit half the budget if needed. The data sits between random BEGIN and END delimiter lines. Before the transcript the message holds an `EXISTING RULES` block in its own random delimiters (same untrusted-data treatment): one `- slug: description` line for each live `feedback` entry of both stores, newest first, whole lines only, at most `existing_rules_chars` characters (the oldest entries drop first, an undated entry by file time; a description is cut to one line of at most 300 characters, control and invisible characters removed). It is absent when the cap is 0 or no entry fits. **Private entries are in it**: the API already receives private transcripts, so the existing private rule descriptions go to the model too. `--dry-run` shows the block.
- **Skips**: a session with fewer than `min_human_turns` human turns is not sent; it is recorded in `reviewed.json` as skipped and checked again on the next run. The already-reviewed check runs first, so a raised threshold never overwrites the record of a reviewed session or orphans its proposals.
- **Lock**: a run holds an exclusive `flock` on `<state>/.review.lock` (mode 600) for the whole check, model run, staging and record sequence, and reads `reviewed.json` under it. A second `propose` exits 2 with "another review is running" and makes no model call, so two runs never pay for one session or overwrite each other's record. `--dry-run` takes no lock.
- **Runner**: `review.default_runner` runs `claude -p` with the leak judge's flags (`--safe-mode --tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands --no-session-persistence --permission-prompts none --output-format json`), the transcript on stdin, a fixed system prompt, a temp working directory and `--max-budget-usd 0.50`. Auth is the setup-token file of the eval runner (`$AGENT_EVALS_CONFIG_DIR` or `~/.config/agent-evals`, file `claude-token`, mode 600) passed as `CLAUDE_CODE_OAUTH_TOKEN`; `ANTHROPIC_*` and other `CLAUDE_CODE_*` variables are removed from the child, and a missing token stops the run before `claude` starts, so the keychain is never used. The timeout is 300 s. The envelope must have `is_error` false, `subtype` `success` and a string `result`; anything else (a budget stop included) is a runner error. stderr of `claude` is dropped because it can echo input. Tests pass a fake runner (`runner(system_prompt, input_text, model, max_budget)` returning text); no test calls the network.
- **Output schema**: a JSON array of at most 10 proposals, optionally inside one outer code fence. Each proposal has exactly `type` (`feedback`, `user`, `reference`), `title` (120 characters, one line), `slug` (`[a-z0-9][a-z0-9-]{2,80}`, unique), `description` (300, one line), `why` and `how_to_apply` (1500 each), `suggested_store` (`private` or `public`) and `evidence` (1 to 5 objects `{turn, quote}`, quote at most 200 characters), plus the optional `existing_slug` (a slug string; any other type, `null` included, or a bad slug fails the run). Unknown or missing keys, wrong types (a boolean is not an integer), oversize fields, control characters, invisible or separator characters (Unicode categories Cf, Cs, Co, Zl, Zp: zero-width and soft-hyphen marks, bidi controls, lone surrogates, private use, line and paragraph separators), duplicate JSON keys, `NaN` and a bad slug fail the whole run.
- **Evidence check**: every quote must be at least 5 words and 25 characters (after whitespace is collapsed; `MIN_QUOTE_WORDS`, `MIN_QUOTE_CHARS`) and a substring of the named turn, which must be a human turn the model was shown. A cut marker is not the person's words: a quote must sit inside one kept piece of the turn. The check uses the stored turn text, never the formatted input, so a fake `[turn N]` header inside a human turn proves nothing. A proposal with any unverified quote is dropped and counted (`dropped`); it is not an error.
- **Dedupe**: both KB stores (`$KB_ROOT`, default `~/.agents/kb`) are read in process through `kbentry` (one scan feeds the EXISTING RULES block and the checks below). In order, the first match makes the proposal `kind: update` with `existing_slug` and `existing_store`: (1) a model-claimed `existing_slug` that exactly equals the slug of a live entry (the claim is never trusted: an unknown slug is ignored and the staged file gets `dedupe_note: existing_slug_unverified`); (2) a live entry with the same slug (a date prefix is ignored) or a title with at least 0.7 word overlap; (3) a description whose content words (lowercase alphanumerics minus a small stop list) overlap an existing description by at least `DUP_OVERLAP` (0.5, Jaccard): the same `update`, plus `dup_suspect: true` and `dedupe_note: description_overlap`. Otherwise `kind: new`. The staged file always has `kind`, `existing_slug`, `existing_store`, `dup_suspect` and `dedupe_note`.
- **Indirect corrections**: the system prompt tells the model to treat a repeated request, a complaint about repeated behaviour, a rejected or redirected action and "I already answered" as corrections, with the opposite of the objected behaviour as the rule and the human turn as the evidence. It also says to state only what the human said or the transcript shows, and to propose nothing for an unchanged existing rule. Whether a model follows this is not tested offline (the runner is fake); measure it with a real run.
- **Leak scan**: every text field and quote goes through the `kb/leakcheck` builtin and private patterns, on the text and on its NFKC form. `leak_flag: true` forces `suggested_store` to `private`, and `leak_reasons` says why: `pattern` (any hit, a `warn` such as a short hostname included), `non-ascii` (any non-ASCII character left after NFKC: look-alike letters such as a Cyrillic `a` slip past text patterns, so the flag fails closed) and `no-private-patterns` (the private patterns file is missing, so every proposal is flagged and `propose` prints one stderr warning line). The scan prints nothing (the stock scanner echoes the match). The flag is a best-effort filter, not a guarantee: public is only ever a suggestion, and the person confirms it before anything is published.
- **Staging**: `<state>/proposals/<session id>/<n>.json` (folders 700, files 600; numbered names, so model text never forms a path) and `<state>/reviewed.json` (session id, `reviewed_at`, `input_hash`, `proposals`, `dropped`, or `skipped`; the hash covers the system prompt, the size cap and the selected turns, so it is the same for an unchanged session and changes when a turn is added). The folder is built beside the final one and renamed in. A session already reviewed is not sent again unless `--force`, which replaces its proposals. A model, schema or runner failure writes nothing and exits 2 with one line.
- **Cost bound**: `--max-budget-usd` is the spend cap, on top of the input size cap and the timeout. The flag exists in `claude` 2.1; if a future version drops it, `claude` fails and the review exits 2.

## Schema

Table `files` (path, size, mtime_ns, session_id, status, turns, malformed, oversized, skipped), table `turns` (path, session_id, project, ts, idx, role, origin, marked, tools, truncated, text), FTS5 table `turns_fts` over `text` and `tools` (porter, unicode61), table `meta` (schema version, last index time). A schema mismatch makes `index` rebuild everything.

## How origin was decided

Measured on one machine's Claude Code transcripts (54 files, 16.2k user records after the sidechain, meta and compact drops; field names and enum values only, never text):

| Field | Values among kept user records | Verdict |
|-------|-------------------------------|---------|
| `origin.kind` | `human` 1142, `task-notification` 212, absent 14860 (14707 of those are tool-result-only records) | Record-level. Human and machine records separate cleanly on it (no conflicting field was seen). Peer messages (`peer`, 256) are also `isMeta` and already dropped |
| `turnOrigin` | `human` 1174, `task_notification` 153, `sdk` 18, `auto_continuation` 2 | Turn-level, not record-level: 32 command-output records carry `human`. Fallback only, after the wrapper check |
| `promptSource` | `typed` 730, `queued` 253, `system` 212, `sdk` 81, `suggestion_accepted` 78 | `sdk` is mixed: 59 are `origin` human (the desktop app sending a typed prompt), 14 are headless `sdk-cli` prompts (machine). Never use alone when `origin` exists |
| `isMeta`, `isSidechain`, `isCompactSummary` | already dropped by the reader | Not markers for the rest |
| `userType` | `external` on every record | Useless |
| `entrypoint` | `cli`, `claude-desktop`, `sdk-cli` | Not a marker: desktop turns are typed by the person |
| `isVirtual`, `turnCompanion`, `sourceToolAssistantUUID`, `queueTranscriptOnly` | never set on a text record | Not needed |
| `queue-operation` records | separate record type | Not read |

Reliability: on that corpus 1405 of the 1506 kept text records carry `origin.kind`, `turnOrigin` or `promptSource`. The other 101 carry none: they are bash input and slash commands (human), interrupt notices and command output (machine). No plain-text turn was unmarked, so the "no field: human" default decided nothing there. It exists for transcripts written before the fields did, where only typed prompts are plain text; the `user_unmarked` count in `status` shows how many turns rest on it. Limits: a person who pastes a subagent report into a prompt is human by this rule, and `origin.kind` values are a harness detail that can change (an unknown kind other than `human` is machine, so a new human-typed kind would be hidden until the reader maps it).

## Security

- Tool result bodies, tool inputs and thinking are never stored: they are bulky and may hold secrets the user never typed.
- Output passes through `clean_text`, so a transcript cannot inject terminal escapes.
- The index holds private conversation text. Search and show output is private: do not paste it into public content.

## Reader contract

A reader lives in `readers/<harness>.py` and exposes two functions. It imports only the standard library and `normalize`.

- `discover(root=None)` returns a sorted list of transcript paths. It expands `~` at call time.
- `read(path)` returns an object with `turns`, `session_id` and these stats: `records` (user and assistant records seen), `kept`, `malformed_lines`, `oversized_lines`, `skipped_records`, `unreadable`. It never raises on bad input and never prints.

Turn schema (`normalize.build_turn`): `session_id`, `project` (the recorded cwd as is), `ts` (ISO-8601 as recorded, `""` if missing), `idx` (0-based over kept turns in file order), `role` (`user` or `assistant`), `origin` (`human` or `machine`), `marked` (false when no harness field decided a user turn's origin), `text`, `tools` (tool names), `truncated`.

Rules the Claude reader applies:

- Only text blocks become `text`. Tool results, thinking, images and unknown blocks are dropped: they are bulky or not what the user said.
- Sidechain, meta and compact-summary records are dropped: harness-generated, not real conversation.
- `<system-reminder>` blocks and local-command output are removed: injected context. Command name and args tags lose their tags but keep their text.
- `clean_text` strips ANSI sequences and control characters (except newline and tab) and turns CRLF into LF.
- Text over `TEXT_CAP` (20000 chars) is cut and `truncated` is true.
- A turn with empty text and no tools is dropped. An assistant turn with only tool calls is kept with text `""`, so tool names stay searchable.
- A line over 8 MB is skipped unparsed and counted in `oversized_lines`. A line that is not a JSON object is counted in `malformed_lines`.
- Origin of a user turn (`classify_origin`), first match wins: `origin.kind` on the record (`human` is human, any other kind is machine); text that starts with a harness wrapper (task notification, command stdout or stderr, local-command caveat, teammate message) or an interrupt notice (machine, unmarked); `turnOrigin` (`human` is human, anything else machine); `promptSource` (`typed`, `queued` and `suggestion_accepted` are human, anything else machine); no field at all: human, unmarked. Assistant turns are `machine`. Tool-result-only user records have no text and are dropped, so they never reach the index.
- Fail closed: a file over 10 KB with zero user or assistant records sets `unreadable`, returns no turns, and the caller lists its path.

A new harness (`readers/<name>.py`) adds a module with the same two functions and the same turn schema. Reuse `normalize.build_turn`, so caps and cleaning stay identical.
