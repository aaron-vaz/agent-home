# kb/learn

Per-machine recall over past agent session transcripts. Search output is private by nature: never put it in public content.

## Usage

```bash
kb/kb-learn index [--full]
kb/kb-learn search QUERY [--project TEXT] [--since YYYY-MM-DD] [--role user|assistant] [--include-machine] [--limit N] [--json]
kb/kb-learn show SESSION_PREFIX [--turn N] [--context N]
kb/kb-learn status
```

- `index` reads only files whose size or mtime changed, drops turns of deleted files, and prints counts. `--full` rebuilds everything. After a schema change (the version is stored in `meta`), `index` rebuilds the whole index by itself and says so on stderr; `search`, `show` and `status` exit 2 with "run 'kb-learn index'" until then.
- `search` takes plain words. Every word is quoted for FTS5, so `OR`, `NEAR(`, `*`, `text:` and stray quotes are text, not syntax. A quoted phrase matches as a phrase. `--project` is a substring of the recorded cwd. `--limit` defaults to 10. By default a hit is an assistant turn or a user turn the person wrote (`origin` human), so `--role user` means human turns. `--include-machine` adds user turns the harness or an agent wrote (subagent reports, task notifications, headless prompts, command output); they print as `user (machine)`.
- `show` takes a session id prefix. `--turn N` prints turns N-C to N+C (`--context`, default 2). When files share one session id, the counts treat them as one session and `show` prints each file's turns under a `== <path>` line.
- `status` prints the counts and, for user turns, `user_human`, `user_machine` and `user_unmarked` (turns no harness field decided).
- Exit codes: 0 ok or no results, 1 usage error or unknown or ambiguous session, 2 config, FTS5, state dir, index or unreadable-transcript error.

## State and config

- State dir: `$KB_LEARN_STATE`, else `$XDG_STATE_HOME/agent-home/learn`, else `~/.local/state/agent-home/learn`. Mode 700, with `index.db` at 600. A path inside this repo (including a symlink or a differently cased path into it) is refused, and so is an existing state dir with group or other permissions (`chmod 700` it). `index --full` also replaces a corrupt `index.db`; `search --json` prints `[]` when nothing matches.
- Transcripts default to `~/.claude/projects/*/*.jsonl`.
- Config `~/.config/agent-home/learn.json` is optional. Keys: `harness` (a name with a `readers/<name>.py`, default `claude`) and `transcripts_root` (a path). Anything else is an error.
- `KB_LEARN_PYTHON` picks the interpreter used by `kb/kb-learn`. It needs SQLite with FTS5.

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
