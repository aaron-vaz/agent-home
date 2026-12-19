# Leak check

A git `pre-push` hook for public repos. It scans what a push adds and stops the push when it finds private data: tokens, private hosts, internal IPs, personal paths and e-mails, and anything a model judge flags. The hook is generic. The names and patterns that are private to one machine stay in per-machine files that are never tracked.

## What it checks

For each ref git pushes, the hook scans only the new commits. It uses the exact shas git gives on stdin and never re-resolves a ref name.

- **New commits per pushed sha**: `git rev-list <sha> --not --remotes=<remote>`, and the remote sha when it exists locally. A branch delete scans nothing.
- **Added lines** of each commit, with `file:line` taken from the hunk headers. Lines that already exist in the repo are not scanned again.
- **Paths** of new and renamed files.
- **Binary files**: a blob with a NUL byte in its first 8000 bytes is warned about. Up to 1 MiB its added lines are still pattern-scanned (decoded with replacement characters) but never shown to the judge. Over 1 MiB it blocks, and the size is checked before any diff is built, so a huge blob is never loaded. A large binary that is unchanged (a pure rename or a mode change) passes. Any blob up to 1 MiB that starts with a UTF-16 BOM or has a NUL byte in its first 1 MiB is also decoded as UTF-16 little- and big-endian and pattern-scanned, and a BOM file's patch lines never reach the judge. Deleted files are not inspected, and their removed content does not count against the diff cap.
- **Submodules** (gitlinks): the path is scanned. The commit they point to is not inspected: a `WARN submodule` line says so, and it does not block.
- **Signature headers** (`gpgsig`, `gpgsig-sha256`, and the PGP signature block inside `mergetag`): scanned by the patterns only, and not shown to the judge.
- **Diff size**: the hook reads at most 64 MiB of patch per push (`PATCH_CAP` in `leakcheck.py`). A larger text diff blocks with `diff too large to inspect`.
- **Commit messages**: subject, body and trailers.
- **Author and committer identities**: the e-mail is checked against the allowlist. The identity lines are not shown to the judge, because the judge never sees the allowlist.
- **Tag messages and tagger e-mail** (checked like an author e-mail) for an annotated tag, then the commit it points to.
- **Merges** are diffed against the first parent only. Root commits are diffed against the empty tree.
- **Push to a URL** (not a named remote) has no remote-tracking refs, so the hook scans the whole history. It fails closed: a large first push is slow, never skipped.

The hook scans in two steps. The pattern scan is a hard gate: a block hit stops the push. The judge (a model call) runs only when the pattern scan found no block. The judge can add a block. It cannot remove one.

Hit lines look like `BLOCK [builtin:<name>] <short sha> <path>:<line>: <matched text>`. A hit from your private patterns names the line number in the private file (`[private pattern #N]`), never the pattern text.

## Built-in classes

Source: `builtin-patterns.txt` (one line per class: severity, name, regex). The regexes use character classes so this repo does not match its own patterns.

| Class | Severity | Why |
|-------|----------|-----|
| Private key blocks | block | A key in a public repo is a full compromise. |
| Token prefixes: GitHub (`gh*_`, `github_pat_`), Anthropic, OpenAI, AWS access keys, Slack, Google API keys | block | Live credentials. |
| RFC 1918 IPv4 addresses (`10.x.y.z`, `172.16-31.x.y`, `192.168.x.y`) | block | Shows the shape of a private network. |
| Hostnames ending in `.internal`, with any number of labels | block | The suffix is only used for private names. |
| Hostnames with two or more labels before `.home`, `.lan` or `.local` (for example `nas.example-lab[.]home`) | block | A multi-label name is a real private host. |
| Hostnames with exactly one label before `.home`, `.lan` or `.local` (for example `nas[.]local`) | warn | Docs and code use short names such as `self[.]home` as examples. |
| claude.ai code-session URLs | block | A session link gives access to a private conversation. |
| The Claude session trailer in a commit message | block | Same reason. |
| E-mail addresses that are not allowlisted | block | Personal or employer addresses. |
| Home path of the current user (the absolute `/Users/<name>/` or `/home/<name>/` of this machine) | block | It names a real person. |
| Any other `/Users/<name>/` or `/home/<name>/` path | warn | Docs and examples use them. The name is generic unless it is this machine's user. |
| Author or committer e-mail not on the allowlist | block | The hint names `~/.config/mnemosyne/leak-check-emails`. |
| Binary file of 1 MiB or less | warn | The content is not inspected. |
| Binary file of more than 1 MiB | block | Too large to trust without inspection. |
| Your private patterns | block | Every private pattern blocks. |

## Rule-text allowlist

Some tracked files quote the session-URL and session-trailer rule on purpose: the global instructions, a skill, the Claude adapter README, a hook and its test. `rule-text-allowlist.txt` lists them so a scan of the whole history or file set does not block on them.

```
# <repo path> <pattern name>
global/AGENTS.md session-url
global/AGENTS.md session-trailer
```

- One entry per line: an exact repo path (no globs, no directories, no `./`, no `..`, not absolute), whitespace, and `session-url` or `session-trailer`. `#` starts a comment.
- An entry ignores that one pattern in the **content** of that one file. The file path, commit messages, tag messages and headers are never exempt. The same text in any other path still blocks.
- Only those two pattern names are accepted, so a token, an e-mail or an IP address cannot be allowlisted this way. The judge still reads the lines and can add a block.
- The file is read from `kb/leakcheck/` and applies to every guarded repo by path, so a guarded repo with a file at a listed path gets the same exemption.
- It fails closed: a malformed line (wrong field count, unknown pattern name, glob, absolute or unnormalised path) stops the push and `scan-files` with `rule-text allowlist malformed at line N`. A missing file means no entries.
- Steps to add an entry: [runbook](../../docs/runbooks.md#allow-rule-text-in-a-file).

A hostname does not match when the suffix is followed by `(`, `=` or `[` (code such as `Path.home()` or `self.home = x`), by another label character, or by a dot and an alphanumeric (`settings.local.json`).

E-mail allowlist, built in: `noreply@anthropic.com`, `noreply@github.com`, `*@users.noreply.github.com`, the SSH remote users `git@github.com`, `git@gitlab.com` and `git@bitbucket.org`, the domains `example.com`, `example.org` and `example.net`, and the suffixes `.invalid`, `.test` and `.example`.

A warn hit prints `WARN ...` and never stops the push.

## Per-machine files

All paths come from `$HOME`. No environment variable moves them. None of them is tracked.

| File | What |
|------|------|
| `~/.config/mnemosyne/leak-check.json` | Judge config: `harness`, optional `model`, optional `timeout_seconds` |
| `~/.config/mnemosyne/leak-check-emails` | Extra allowed e-mails |
| `~/.config/mnemosyne/public-repos` | Repos that get the hook |
| `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private/leak-patterns.txt` | Your private regexes |
| `~/.local/state/mnemosyne/leak-check.log` | Log of bypasses |

`leak-check.json`:

```json
{"harness": "claude", "model": "claude-haiku-5-5", "timeout_seconds": 120}
```

- No file means no judge is configured. The hook warns and asks (see "The y/N prompt").
- A file that is not valid JSON, has no `harness`, has a harness name that does not match `^[a-z0-9][a-z0-9-]*$`, or names a harness with no adapter file is a broken config. A broken config blocks the push.
- `timeout_seconds` defaults to 120 and is clamped to 10..600. `model` may be empty: the harness default is used.

`leak-check-emails`: one address per line, matched case-insensitively and exactly. A line that starts with `@` allows a whole domain. `#` starts a comment. A missing file means the built-in allowlist only.

```
# my commit identity
dana@quillfeather-corp.test
@quillfeather-corp.test
```

`public-repos`: absolute repo paths, one per line, `#` comments. A relative line is rejected with a warning.

```
/path/to/public-repo-one
/path/to/public-repo-two
```

`leak-patterns.txt`: one Python regex per line, matched case-insensitively, `#` comments, every pattern is a block. Put employer names, internal product names and private hosts here, never in this repo. If the file is missing, the hook prints `private patterns file not found; built-in patterns only` and continues. An invalid regex blocks with `private pattern #N is not a valid regex`.

```
# example only
Quillfeather Ltd
vault\.quillfeather\.example-lab
```

## Install on a machine

1. List the public repos in `~/.config/mnemosyne/public-repos` (see above).
2. Install the hook:

```bash
kb/leakcheck/leakcheck-install install --dry-run
kb/leakcheck/leakcheck-install install
kb/leakcheck/leakcheck-install status
```

- `install` links `<hooks dir>/pre-push` to `kb/leakcheck/pre-push` in each listed repo. You can also pass repo paths as arguments instead of using the list.
- The hooks dir is the one git reports, so `core.hooksPath` is honoured. The helper does not create a hooks dir outside the git dir unless `core.hooksPath` is set.
- A repo with its own `pre-push` hook is left alone. `install --chain` moves that hook to `pre-push.chained` and links ours. The leak check runs the chained hook first, with the same arguments and the same stdin. If the chained hook fails, the push stops. It refuses when `pre-push.chained` already exists.
- `install` refuses a repo where `pre-push.chained` exists but `pre-push` does not. It does not adopt a chained hook it did not create.
- `install` relinks a stale link of ours (a symlink whose target ends in `/kb/leakcheck/pre-push` but is not the current one) and prints `relinked`.
- `uninstall` removes only our link. It moves `pre-push.chained` back only when it removed our link in the same run and nothing else exists at `pre-push`. It never touches a foreign hook.
- `status` prints `installed`, `foreign`, `not installed` or `BROKEN` per repo. It exits non-zero when any repo is broken or not installed.
- **Moving mnemosyne leaves a dangling link.** Git skips a hook it cannot run, so the push passes unchecked. Run `kb/leakcheck/leakcheck-install status`, then `install`, to relink. `BROKEN` means the link target is missing or points at another mnemosyne.
- `install.sh` runs `leakcheck-install install` when `public-repos` exists. If a repo fails, it prints a warning and goes on. Without the list, it prints a hint that points here.

## The judge

The judge is a model call that reads the same added lines, paths and commit messages, and answers allow or block. It catches what regexes cannot: an employer name, a customer name, a private project name.

- The hook picks the adapter `adapters/<harness>.sh` from `leak-check.json`.
- The prompt marks the material between random delimiters (`LEAKCHECK-DATA-<32 hex>-BEGIN` and `-END`) and tells the model to treat it as data. The hook makes a new token if the material contains it.
- Nothing is cut. Material above 200000 bytes is judged in several calls. The hook first packs on file boundaries: a commit, a tag or one file's added lines stays whole in one call when it fits. A unit over the cap is split on line boundaries (a line over the cap at a character boundary), and its first piece fills the space left in the call before it. A part that starts inside a split file begins with a `## (continued) <first line>` header.
- **The push target's owner is public.** The hook parses the push URL that git passes (`git@host:owner/repo.git`, `ssh://[user@]host[:port]/owner/repo.git`, `https://[user[:pass]@]host/owner/repo.git`, `git://`; user info and port are dropped) and adds one trusted line to every call, outside the delimiters: the push goes to `host/owner/repo`, and the owner handle and URLs of that owner's repositories on that host (also `raw.githubusercontent.com/<owner>/` for `github.com`) are public by definition and not a leak by themselves. Without it the judge sometimes blocks a push to `github.com/<owner>/...` for the clone URL of another repo of the same owner. Only the parsed URL feeds the line, never the material, and host, owner and repo must match `[A-Za-z0-9._-]` (and be exactly `owner/repo`, so no subgroup paths) or the line is left out. A local path, a `file://` URL or anything else unparsable adds no line. The pattern scan is unchanged, and e-mail addresses, other handles, hosts and credentials are judged as before. If the owner is a company, its handle is covered too: keep the company name itself out of the added text. Test the path with `judge --harness <name> --push-url <url>`.
- If file-boundary packing needs more than 8 calls, the hook repacks as a stream: it fills every call to the cap and splits a unit wherever the call is full, on a line boundary. Only material that still needs more than 8 calls blocks.
- Each call gets at most 200000 bytes, its own random delimiters, the system prompt and one trusted line that says `This is part i of n of one push` and that the other parts are judged apart (a single-call push has no such line). The push is allowed only if every part allows. The hook stops at the first part that blocks or fails, and it prints `BLOCK [judge] part i of n: <reason>` (`BLOCK [judge] part i of n` when the part gave no reason).
- At most 8 calls: material up to about 1.6 MB (8 x 200000 bytes, less one continuation header per part) is judged. A push above that blocks before any call (`BLOCK judge material is N bytes, more than 8 judge calls ...`). Worst-case spend is 8 x USD 0.25 (`--max-budget-usd` of the Claude adapter) = USD 2.00 a push. Worst-case time is 8 x `timeout_seconds`: 16 minutes at the default 120 s, 80 minutes at the 600 s maximum.
- Isolation from the user's CLAUDE.md, plugins and hooks comes from the flags `--safe-mode`, `--setting-sources ""`, `--strict-mcp-config` and `--tools ""`. No offline test proves it. This is an open item.
- The Claude adapter runs `claude -p --safe-mode --tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands --no-session-persistence --permission-prompts none --max-budget-usd 0.25 --output-format json` with a fixed system prompt, in an empty temp directory. The model has no tools, no MCP servers, no settings and no session history. The budget is a per-call spend limit, and it must stay above the cost of the 200000-byte input cap (about 50K tokens). If it is lower, a large diff makes `claude` fail and the hook blocks.
- The adapter does **not** use `--bare`. `--bare` refuses OAuth, and the judge needs the real login.
- The output must be strict JSON: after trimming, an object with exactly the keys `verdict` (`allow` or `block`) and `reasons` (a list of at most 20 strings of at most 500 characters). Anything else is `judge output malformed` and blocks.
- The judge can only add a block. A pattern block is final, and an `allow` does not clear it.

Fail-closed list. Each of these blocks the push:

- the config is broken
- the adapter exits with any code other than 0 or 127
- the timeout passes (the hook kills the whole process group)
- the adapter writes more than 64 KiB
- the JSON is malformed or has the wrong keys
- the verdict is `block`
- any part's verdict is `block` or its call fails (the other parts are not judged after that)
- the material needs more than 8 judge calls
- the harness reports missing (exit 127) after an earlier part ran (`part i of n: judge failed: harness reported missing after earlier parts ran`)

## The y/N prompt

When the judge cannot run, the hook prints `WARNING: agent leak check did not run (<reason>)` and asks `Push anyway? [y/N]` on the terminal. This happens only when:

- no harness is configured, or the harness binary is not installed (adapter exit 127 on the first call), and
- the pattern scan found no block.

A harness that goes missing on a later part of a multi-part push does not prompt: it blocks, because the earlier parts were judged and the rest were not.

Only `y` or `yes` (any case) lets the push go. Any other answer stops it. The hook flushes typeahead before it asks, so keys typed earlier do not answer. No answer within 120 seconds counts as N. If the hook cannot open a terminal (a script, CI or an IDE), it prints `no terminal: push stopped` and exits 1.

## For humans

The bypass skips the whole hook, including the pattern scan. It is the only way past a pattern hit. Use it when you have read the hit and know it is a false positive, for example when you re-add a line that is meant to contain a blocked pattern.

```bash
MNEMOSYNE_LEAK_CHECK=skip git push origin main
```

- Any other non-empty value of the variable is an error and stops the push.
- The bypass also skips a chained hook (`pre-push.chained`).
- Each bypass is logged to `~/.local/state/mnemosyne/leak-check.log` as one tab-separated line: UTC time, `skip`, repo, remote name, URL (user info removed) and the local ref names. The log never holds pattern text.
- Agents must not use the bypass. If a push is blocked, fix the content or ask a human.

## Trust model and limits

- The hook treats a commit as already public when it is reachable from any local remote-tracking ref of the push remote (`refs/remotes/<name>/*`). It does not scan those commits.
- So these cases skip the scan: a stale tracking ref after `git remote set-url`, a remote with a private fetch URL and a public push URL, and a tracking ref that someone created by hand.
- A push to a bare URL has no tracking refs, so the hook scans the whole history.
- Git has bypasses outside the hook: `git push --no-verify`, and overriding `core.hooksPath` for one command. The hook cannot stop them. It guards against accidents and agents, not against a determined user.
- A dangling link after moving mnemosyne disables the hook. See "Install on a machine".

## Add a harness adapter

An adapter is an executable file `kb/leakcheck/adapters/<harness>.sh` (or `.py`). The harness name must match `^[a-z0-9][a-z0-9-]*$`. Contract:

| Item | Value |
|------|-------|
| stdin | The full prompt |
| stdout | The raw model text only (the hook reads at most 64 KiB) |
| env | `LEAKCHECK_MODEL`: the model, or empty for the harness default |
| cwd | An empty temp directory (mode 0700) made by the hook |
| exit 0 | Success |
| exit 127 | The harness binary is not installed. The hook warns and asks y/N |
| other exit | Error. The hook blocks |

Rules: give the model no tools and no write access, do not print stderr from the harness (it can echo the input), and let the hook enforce the timeout. Then set `"harness": "<name>"` in `leak-check.json`. Check it with `python3 -I kb/leakcheck/leakcheck.py judge --harness <name>` with material on stdin (add `--push-url <url>` to include the owner line; `test-live.sh` is fixed to the Claude harness).

## Failure modes

| Symptom | Cause | What to do |
|---------|-------|------------|
| `BLOCK [builtin:...]` | A built-in pattern matched an added line, path, message or e-mail | Remove the content. For an e-mail, add it to `leak-check-emails` only if it is safe to publish. |
| `BLOCK [private pattern #N]` | Line N of `leak-patterns.txt` matched | Remove the content |
| `private pattern #N is not a valid regex` | Bad regex in the private file | Fix line N |
| `leak check configuration is broken` | Bad `leak-check.json` or no adapter | Fix the file or add the adapter |
| `agent leak check did not run` | No harness, or the binary is missing | Answer the prompt, or install the harness |
| `no terminal: push stopped` | The prompt needs a terminal | Push from a terminal |
| `BLOCK [judge] part i of n: ...` | A large push is judged in n parts and part i blocked. The parts after it were not judged. | Read the reason and fix the content, as for any judge block |
| `BLOCK [judge] part i of n: judge failed: harness reported missing after earlier parts ran` | The harness disappeared between the parts of a large push. The push is stopped, with no y/N prompt. | Fix the harness install and push again |
| `BLOCK judge material is N bytes, more than 8 judge calls of 200000 bytes` | The push has more than 8 x 200000 bytes of judge material | Push fewer commits at a time (`git push origin <sha>:<branch>`), or a human reads the diff and uses the bypass: [runbook](../../docs/runbooks.md#read-a-leak-check-block) |
| `judge output malformed` | The model did not return the strict JSON | Push again. If it repeats, check the adapter and model. |
| Judge timeout | The harness was slow | Raise `timeout_seconds` (maximum 600) |
| `rule-text allowlist malformed at line N` | A bad line in `rule-text-allowlist.txt` | Fix line N: exact path, then `session-url` or `session-trailer` |
| `... push stopped` after a git error | The hook could not read git output, a pattern file or the allowlist | Read the message. The hook never lets a push through when it cannot scan. |
| A large first push is slow | URL push with no remote-tracking refs scans the whole history | Push to a named remote |

## Tests

- `bash tests/test-leakcheck.sh`: offline, table-driven, with a fake `HOME`. It needs no model and no network.
- `kb/leakcheck/test-live.sh [--model M]`: live. It makes 3 judge calls (a leak, a clean diff and a prompt-injection attempt) with the real login and costs tokens. It is not part of the offline suite.

The evals runner (`kb/evals/`) has no judge case kind on purpose. It is built around agent runs in a sandboxed throwaway home with the eval token. The judge is one stdin-to-stdout call, so a separate 3-case script is smaller, and it keeps the eval token out of the judge.
