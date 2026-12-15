# kb/learn

Per-machine recall over past agent session transcripts. Search output is private by nature: never put it in public content.

## Reader contract

A reader lives in `readers/<harness>.py` and exposes two functions. It imports only the standard library and `normalize`.

- `discover(root=None)` returns a sorted list of transcript paths. It expands `~` at call time.
- `read(path)` returns an object with `turns`, `session_id` and these stats: `records` (user and assistant records seen), `kept`, `malformed_lines`, `oversized_lines`, `skipped_records`, `unreadable`. It never raises on bad input and never prints.

Turn schema (`normalize.build_turn`): `session_id`, `project` (the recorded cwd as is), `ts` (ISO-8601 as recorded, `""` if missing), `idx` (0-based over kept turns in file order), `role` (`user` or `assistant`), `text`, `tools` (tool names), `truncated`.

Rules the Claude reader applies:

- Only text blocks become `text`. Tool results, thinking, images and unknown blocks are dropped: they are bulky or not what the user said.
- Sidechain, meta and compact-summary records are dropped: harness-generated, not real conversation.
- `<system-reminder>` blocks and local-command output are removed: injected context. Command name and args tags lose their tags but keep their text.
- `clean_text` strips ANSI sequences and control characters (except newline and tab) and turns CRLF into LF.
- Text over `TEXT_CAP` (20000 chars) is cut and `truncated` is true.
- A turn with empty text and no tools is dropped. An assistant turn with only tool calls is kept with text `""`, so tool names stay searchable.
- A line over 8 MB is skipped unparsed and counted in `oversized_lines`. A line that is not a JSON object is counted in `malformed_lines`.
- Fail closed: a file over 10 KB with zero user or assistant records sets `unreadable`, returns no turns, and the caller lists its path.

A new harness (for example `readers/opencode.py`) adds a module with the same two functions and the same turn schema. Reuse `normalize.build_turn`, so caps and cleaning stay identical.
