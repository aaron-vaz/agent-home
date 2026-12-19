# Personal Claude Code Config

Adapted from work config. Minimal foundation — add plugins, MCP servers, and skills as needed.

## Structure

Source: `adapters/claude/` in the mnemosyne repo (cloned to `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}`). `install.sh` links these into `~/.claude`:

```
~/.claude/
├── CLAUDE.md              # Claude-only delegation rules; imports global/AGENTS.md and persona.md
├── persona.md             # Communication style (linked from global/persona.md)
├── settings.json          # Permissions, env, model config
├── mcp.json               # MCP server registrations (also linked as ~/.mcp.json)
├── README.md              # This file
│
├── rules/                 # Coding rules (some path-scoped via paths:)
├── hooks/                 # Hook scripts and status line scripts
├── agents/                # Agent definitions
├── skills/                # Skills (linked from the repo's skills/)
├── references/            # Reference docs (loaded on demand)
├── scripts/               # claude-with-secrets, notify.sh
├── startup/               # Session initialization prompts
├── tests/                 # Mechanical tests
├── workflows/             # Behavioral test workflows
│
├── kb/                    # Link to the knowledge base (kb/install.sh)
│   ├── entries/           # YAML-frontmatter entries
│   ├── private/           # Untracked private store (entries that name private things)
│   ├── search-kb.sh       # Search by tag/keyword; --brief, --medium, --section <heading>, --full, --usage; ranked FTS5 (OR + bm25), --exact for literal AND, optional --semantic/--hybrid
│   └── audit-kb.sh        # Find stale entries; fails on missing name/type/description, warns on descriptions >300 chars
│
└── sessions/ learnings/ logs/ ideas/ costs/   # Empty runtime directories the installer creates
```

## Key Components

### Hooks

The KB hooks record events to the events log (`KB_EVENTS=off` disables it; see `kb/README.md`).

| Hook | Trigger | Action |
|------|---------|--------|
| SessionStart | Always | `kb-session-context.sh` loads brief KB lines for the project, mandatory `critical: true` rules and project navigation; exports `KB_SESSION_ID`; on compaction clears this session's feedback-push and action-reminder claims |
| SessionStart | Always | `kb-learn-poke.sh` prints `kb-learn status --line` (proposals waiting, reviewer token expiry; at most two lines) and starts `kb-learn run --if-due` detached (stdio on `/dev/null`, never waited for); silent under `KB_LEARN_CHILD` or without the wrapper; always exits 0. Test: `tests/kb-learn-poke-mechanical.sh` |
| SessionStart | Always | `mnemosyne-poke.sh` prints one Mnemosyne health line (`kb/mnemosyne status --line`, from the cached snapshot) only on warn or bad, and refreshes a stale snapshot detached (`snapshot --if-stale`, never waited for); silent under `KB_LEARN_CHILD`; always exits 0. Test: `tests/mnemosyne-poke-mechanical.sh` |
| SessionStart | Always | `stale-worktrees-suggest.sh` lists git worktrees that are clean and merged (local refs only, silent otherwise) with the removal commands, and lists apart those whose upstream is gone (confirm the PR merged first); standing permission in KB `remove-merged-clean-worktrees`. Test: `tests/stale-worktrees-mechanical.sh` |
| PostToolUse/Bash | Review, PR creation, build or test command | `kb-action-reminder.sh` points at the mapped KB entries, once per session+agent+project+action (reset when the session compacts); never blocks |
| PreToolUse/Bash | `gh pr merge` | `kb-action-reminder.sh` denies it once per session+agent+project (reset when the session compacts) with the mapped KB entries as the reason, so they are read before the merge; running it again proceeds. Never denies without recording the claim |
| Notification | `idle_prompt` | `scripts/notify.sh` sends a macOS notification when waiting for input |
| PreToolUse/Bash | `git commit` | `pre-commit-review.sh` suggests a review, `block-planning-commits.sh` checks planning files, `validate-git-usage.sh` checks git usage, `deslop-staged-comments.sh` reports slop in staged comment lines, `run-claude-config-tests.sh` denies the commit when a Claude-config test fails |
| PreToolUse/Bash | `mvn` or `./gradlew` test command | `validate-test-scope.sh` prints a test scope checklist |
| PostToolUse/Edit+Write | After file edits | `run-tests.sh` runs tests (async); `skill-md-review-reminder.sh` reminds of `adversarial-review` after a `SKILL.md` edit |
| PostToolUse/Bash | After any command | `log-bash-command.sh` (synchronous: `kb-session-reminder.sh`, `cutover.sh` and the eval canary read the log) appends `<ISO>: <command>` to `~/.claude/command-log.txt`. Mode 600; at 10 MiB the log rotates to `.1`..`.3` under a non-blocking lock (`lib/private-log.sh`; a held lock skips the rotation, never waits). Env: `COMMAND_LOG`, `CLAUDE_LOG_MAX_BYTES`. Test: `tests/log-tool-calls-mechanical.sh` |
| PostToolUse/every tool | After any tool call | `log-tool-calls.sh` (async) appends `<ISO>\tBash\t<command>` or `<ISO>\tTool\t<name>` to `~/.claude/tool-audit.log` for permission audits. Same mode 600 and rotation as the command log. Env: `TOOL_AUDIT_LOG`, `CLAUDE_LOG_MAX_BYTES`. Test: `tests/log-tool-calls-mechanical.sh` |
| PreToolUse/Bash | Any shell command | `guard-sensitive-paths.sh` denies commands naming `~/.ssh`, `~/.gnupg`, `~/.kube`, `~/.aws`, `~/Library`, `~/.netrc`, `~/.npmrc`, `~/.pypirc`, `~/.git-credentials`, `~/.docker/config.json`, `~/.config/gh` (Bash-side twin of the `Read(~/...)` deny rules). Text match only: catches explicit references, not obfuscation, and can false-positive on commands that merely mention a path. Implicit use (`git push`, `ssh`) is unaffected; a project-level `./.npmrc` is allowed |
| PreToolUse/Bash | `git commit`/`tag`/`notes`/`merge` (any global options), `gh pr`/`issue`/`api`/`release` | `block-session-urls.sh` denies a message or body carrying a `claude.ai/code/session_*` URL or a `Claude-Session:` trailer, inline or in a `-F`/`--body-file` file (KB `no-session-urls-in-external-content`). Tests: `tests/session-urls-mechanical.sh`, `tests/sensitive-paths-mechanical.sh` |
| PreToolUse/Edit+Write+NotebookEdit | Main-thread file edit | `enforce-delegation.sh` denies it and points at `impl-orchestrator` (exempt: `.claude/`, the mnemosyne clone (a valid `MNEMOSYNE_HOME`, or the clone the hook lives in; never `/`, `$HOME` or a parent of it), temp dirs, `CC_MAIN_EDITS=1`) |
| PreToolUse/Read+Edit+Write | First touch of a file type per session+agent | `kb-feedback-push.sh` maps extension (.kt/.kts→kotlin, .py→python, .java→java, .sh→shell, .proto→protobuf, gradle files→gradle, test files→testing) to KB tags, injects `search-kb.sh --type feedback --tag <tag> --brief` results as additionalContext. Deduped per session+agent+tag via state file under `$TMPDIR` (reset when the session compacts); never blocks |
| SessionStart | Always | `checkpoint-pickup-suggest.sh` surfaces the `/pickup` command for an active checkpoint of the project |
| PreCompact | Always | `checkpoint-reminder.sh` nudges to run `/checkpoint` first, unless one is recent |
| UserPromptSubmit | Planning or design keywords | `plan-model-reminder.sh` reminds to switch to a planning-grade model |
| Stop | Session end | `kb-session-reminder.sh` reminds to write a KB entry when commits happened today and no entry was touched (never blocks) |
| SubagentStart | Any subagent spawn | `subagent-track.sh` records agent_id → agent_type for the subagent status line |

Hooks read tool metadata as JSON on stdin and run in the session's working directory, not through `CLAUDE_*` variables: see `references/hooks.md` ("Hook Input Contract"). Contract test: `tests/hook-stdin-contract-mechanical.sh`.

### Skills

| Skill | Purpose |
|-------|---------|
| `checkpoint` | Save session state to a KB entry before a context clear |
| `pickup` | Resume the state saved by `/checkpoint` |
| `deslop` | Classify writing that wastes the reader (filler, vague claims, repeated rationale) |
| `graphify` | Answer codebase questions from a knowledge graph |
| `junior-review-walkthrough` | Walk Aaron through the main session's own finished work |
| `kotlin-review` | Review Kotlin for idiomatic patterns |
| `rex` | Drive the Rex CLI: sessions, tabs, panes |
| `adversarial-review` | Cross-model review at 3 gates (investigation, plan, architecture) |
| `conventional-commits` | Semantic commit message format |
| `grill-me` | Stress-test a plan or design |
| `investigation-intake` | Pre-investigation checklist |
| `jira-writing` | Create Jira issues from notes |
| `self-review` | Review own code as staff engineer |
| `skelly` | Scaffold a new project from a template without prompts |
| `session-archiver` | Archive session to KB (manual) |
| `skill-audit` | Remove token-wasteful content from skills |
| `tech-discovery` | Technical discovery documents |
| `web-design-guidelines` | UI/a11y review |

### Delegation (subagents)

Main session (`cc`, Sonnet) stays open for ad-hoc questions. Anything that edits code is delegated: multi-unit work to `impl-orchestrator`, a single file or artifact straight to `implementer`.

| Agent | Tier | Role |
|-------|------|------|
| `impl-orchestrator` | opus (medium effort) | Plans, splits, dispatches, verifies multi-unit work. No Edit/Write; can spawn workers |
| `implementer` | sonnet | One scoped unit of work (≤ ~5 files), builds and tests before reporting |
| `quick-editor` | sonnet | Mechanical edit, hard limit 3 files |
| `scout` | haiku | Read-only locator, returns `path:line` evidence |
| `pre-commit-reviewer` | none pinned | Code quality checks before commits |
| `test-runner` | haiku | Runs build/tests/lint, categorizes every failure, no edits |
| `change-reviewer` | opus | Independent read-only diff review (must differ from implementer's model) |

- **Enforcement:** `hooks/enforce-delegation.sh` (PreToolUse). `agent_id` in the payload exists only inside subagents, so a missing one means main thread. Don't run the main session with `--agent`.
- **Bypass:** `CC_MAIN_EDITS=1 cc` — `cc`/`mcc` forward it through tmux via `env`, since tmux sessions don't inherit the launching shell's environment.
- **Turn budget and handoff:** every definition has a "Turn budget and handoff" section with its own limit (`maxTurns`): handoff note within the first 3 tool rounds, stop new work at ~70%, report (`PARTIAL` if unfinished) by ~85%. Briefs state the limit and name the handoff and report paths. Standard: `references/subagent-turn-budget-and-handoff.md`.
- **Don't pass `model`** when spawning these agents: a per-call `model` beats the definition's tier.
- **Haiku only for read-only workers:** `scout` and `test-runner` run on haiku; every worker that edits or reviews is sonnet or above.
- **Depth:** `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH=2` in `settings.json` (main → orchestrator → workers). `Agent(type)` allowlists in a subagent's `tools:` are ignored by Claude Code, so the orchestrator's worker list is enforced by its prompt; workers simply have no `Agent` tool.
- **Status line:** `subagentStatusLine` → `hooks/subagent-statusline.js`. Row: status glyph, agent type, model tier (colored), elapsed, context %, tokens, sparkline, effort, label.
- **Tests:** `tests/delegation-mechanical.sh`.
- **Verified harness facts** (model resolution order, status line payload, report and resume mechanics, deny-rule caveats): `references/delegation-stack.md`.
- **Launchers:** `cc` and `mcc` run `claude update` before starting (failure never blocks launch) and start claude via `scripts/claude-with-secrets` (see MCP secrets below).

### Session naming

`startup/session-start.md` (section 3) tells the main session to name itself so parallel sessions are distinguishable: write a 2–4 word kebab-case slug of the *work* (not the repo) to `~/.claude/sessions/.rename-request`, which renames the tmux session within seconds.

- **When:** first user message that states a task, as the first tool call of that turn; the startup turn alone ("Ready") does not rename.
- **Self-check:** a first substantive turn must not end without a rename having been written.
- **Re-name:** once, on a clear pivot to different work. Subagents never rename.
- **Enforcement:** instruction only (no hook), so it depends on the model following the startup prompt.

### Rules

- **Always loaded:** `code-style.md`, `testing.md`, `git.md`, `shell.md`.
- **Path-scoped** (`paths:` frontmatter; load only when Claude reads a matching file): `kotlin.md` (`**/*.kt`, `**/*.kts`), `java.md` (`**/*.java`), `python.md` (`*.py`, `**/*.py`), `spring.md` (`**/*.kt`, `**/*.kts`, `**/*.java`).

### Knowledge Base

```bash
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh "keyword"          # search
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh --tag debugging     # by tag
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh --project myproject # by project
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/audit-kb.sh                      # find stale entries
```

Entry format, semantic search, hooks and action routes: `kb/README.md` in the mnemosyne repo (`${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}`).

Design rationale (flat entries, gitignored TSV index, SessionStart output rules): `references/memory-system.md`.

**Tests:** `tests/kb-search-mechanical.sh`, `tests/kb-feedback-push-mechanical.sh`, `tests/kb-session-reminder-mechanical.sh`, `tests/kb-session-context-mechanical.sh`, `tests/kb-action-reminder-mechanical.sh`, `tests/kb-learn-poke-mechanical.sh`.

## MCP secrets (OS keystore)

MCP configs hold `${VAR}` placeholders, never secret values. `cc`/`mcc` start claude through `scripts/claude-with-secrets`, which reads each secret from the OS keystore (macOS Keychain via `security`, else Linux `secret-tool`), exports it, and then `exec`s claude. Claude Code expands `${VAR}` in `command`, `args`, `env`, `url` and `headers`.

The secret list is per machine and untracked. Create `${XDG_CONFIG_HOME:-~/.config}/claude/secrets.map` (override the path with `CLAUDE_SECRETS_MAP`), one `ENV_VAR keystore-service` pair per line. `scripts/claude-with-secrets.map.example` shows the format.

```bash
# 1. Store the value (prompts for it; -U overwrites)
security add-generic-password -U -a "$USER" -s my-mcp-token -w          # macOS
secret-tool store --label=my-mcp-token service my-mcp-token             # Linux

# 2. Map it to an env var on this machine
echo 'MY_MCP_TOKEN my-mcp-token' >> ~/.config/claude/secrets.map

# 3. Reference it in the MCP config as ${MY_MCP_TOKEN}
```

- **Why a launcher:** a tmux pane does not inherit the launching shell's exports, and `env VAR=secret claude` would leave the secret in the tmux client's argv. The launcher runs inside the pane and reads the keystore there.
- **No map file:** the launcher starts claude with no secrets. `${VAR}` placeholders for unset variables make those MCP servers fail to authenticate.
- **Missing keystore item:** the launcher warns on stderr (names only) and starts claude anyway.
- **Plain `claude` outside `cc`/`mcc` has no secrets.** Run `~/.claude/scripts/claude-with-secrets` instead, or export the variables yourself. A variable already set in the environment is not overwritten.
- **Values are stored raw:** keep prefixes such as `Bearer ` in the MCP config, not in the keystore.

### MCP endpoints (environment, not tracked)

The shipped `mcp.json` names no hosts. Two non-secret variables hold the endpoints, and a server whose variable is unset reports a missing-variable warning in `claude mcp list`:

- `TESSERAE_URL`: base URL of the Tesserae server, passed to the `tesserae-mcp` command.
- `HOMEASSISTANT_MCP_URL`: full URL of the Home Assistant MCP endpoint (`.../api/mcp`).

Export both in `~/.localrc` (per machine, untracked). `cc`/`mcc` reach them through the tmux server environment, which is copied from the shell that started the server, so after you add or change them run `tmux set-environment -g NAME value` or restart the tmux server.

## Setup

Run the installer. Steps and pitfalls: [Set up a new machine](../../docs/runbooks.md#set-up-a-new-machine).

```bash
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/install.sh --dry-run
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/install.sh
```

`adapters/claude/install.sh` runs from the root installer, or on its own. It does this:

1. Skips with a message when `~/.claude` does not exist. Start Claude Code once, then rerun.
2. Warns when `~/.claude/AGENTS.md` exists (it makes the global instructions load twice). It does not remove it.
3. Links `CLAUDE.md`, `persona.md` (from `global/`), `settings.json`, `mcp.json` and `README.md`.
4. Links the directories `agents`, `hooks`, `rules`, `references`, `scripts`, `startup`, `tests` and `workflows`.
5. Links `skills` as one directory on macOS. On Linux it runs `link-skills.sh`, which links each skill into a real `~/.claude/skills` directory and drops links of removed skills.
6. Creates the empty `sessions`, `learnings`, `logs`, `ideas` and `costs` directories.
7. Links `mcp.json` as `~/.mcp.json`.
8. Registers the repo root as the `mnemosyne` marketplace and installs the hooks plugin `mnemosyne@mnemosyne` at user scope, with the `claude` CLI. Without `claude` on `PATH` it warns and goes on.
9. Makes the `*.sh` files in `hooks`, `scripts` and `tests` executable, in the repo.

The installer never replaces a regular file or a foreign link: it skips with a warning. `kb/install.sh` makes the `~/.claude/kb` link. Add MCP servers in `mcp.json`. Add plugins with `/plugin` in Claude Code.

## Customization Points

- **`global/AGENTS.md`** — domain rules, KB and git conventions (always loaded)
- **`persona.md`** — communication style
- **`settings.json`** — permissions, env, model config
- **`plugin/hooks/hooks.json`** — hooks
- **`mcp.json`** — add MCP servers
- **`rules/`** — add language-specific coding rules
- **`skills/`** — add custom skills

## Key Principles

1. **Only do what was requested** — no autonomous refactoring
2. **Execute directly** — don't plan unless asked
3. **Never guess** — look up from source
4. **Parallelize** — independent reads, independent fixes
5. **Cross-model review** — a different model than the one that did the work reviews it
