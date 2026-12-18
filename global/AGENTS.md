# AGENTS.md

Instructions for all AI coding agents acting for Aaron. Tool-specific files (`CLAUDE.md`, `.cursor/rules/`, etc.) import this file or link to it. Edit here, not in the stubs.

## Core Principles

- **Do only what was requested.** No refactor, scope expansion or improvement without asking.
- **Execute directly.** Enter planning or brainstorming mode only when the user says "plan", "design" or "explore".
- **Parallelize independent operations:** reads, fixes, prerequisite checks.
- **Every repo is AI-native.** A short root `AGENTS.md` with a routing table, progressive-disclosure docs (nested `AGENTS.md`, architecture) and a runbook for every repeatable task, so an agent can do anything in the repo with minimal human input. Docs stay true to the code. No plans, specs or decision records in repos: a rule's reason is one sentence beside the rule (KB `delete-completed-plans`, `ai-native-repos-progressive-docs-and-runbooks`).
- **Review with a different model** than the one that did the work (skill `adversarial-review`).
- **Never guess identifiers.** Look names up in source.
- **Never assume library versions.** The manifest (`package.json`, `pyproject.toml`, `Cargo.toml`, `go.mod`, `build.gradle.kts`) is ground truth.

## Repo Discovery (MUST)

When asked about repos, projects or workspaces, run `ls -la ~/.claude/_index/` and follow its symlinks (`_index/code` → `~/Code`, the primary workspace). Never run `ls ~/Code` or `find ~/Code`, and never recite paths from memory: the index is always current and a scan goes stale. Say that you used the index.

## Knowledge Base

Search the KB before you answer questions about past work, decisions or domain topics:

```
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh --tag <tag> --brief
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh <keyword> --brief
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh <slug> --full
```

- **Standing rules, corrections, "what are our rules about X" (MUST):** run `search-kb.sh --type feedback` (add `--tag <topic>`). Do not answer from this file alone: it summarizes, the KB entry has the Why and How. Do the same before an action a past correction may cover.
- "How did we..." / "Why did we..." → search by keyword. Debugging a technology → `--tag <technology>`. Picking up a project → `--tag <project-name>`.
- **Entry types** (`type:` frontmatter, filter with `--type`): `feedback` (standing corrections, evergreen, Why/How shape), `user`/`reference` (durable facts, same shape), `project`/`knowledge` (session logs and long notes, decay on `expires`). Pick the type that matches the content; do not default to `project`.
- Layout and filing: `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/AGENTS.md`.

`MNEMOSYNE_HOME` names the mnemosyne clone; unset, the fallback is the stable symlink `~/.config/mnemosyne/home`. The SessionStart hook prints `mnemosyne root:` and exports the variable; the clone path is also in `~/.config/mnemosyne/root`. On a machine not yet installed after the rename, `~/.config/mnemosyne/home` is missing: use `~/.config/agent-home/home`. <!-- legacy agent-home -->

### Two stores

The KB lives in the public mnemosyne repo, so the store is a disclosure decision, not filing preference.

| Store | Path | Contents |
|-------|------|----------|
| public | `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/entries/` (`rules/`, `projects/<name>/`) | Generic, publishable lessons; tracked in the public repo |
| private | `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private/` (`rules/`, `projects/<name>/`) | Anything naming an employer, a private product, an internal host or endpoint, another person or account, or a private repo's internals. Never tracked |

- **Choose the store by content, at the time of writing.** Public only if the entry names none of the private items. A standing rule about how agents work is usually public: write it as the general principle, without names from the incident. If unsure, use `private/`. A public entry never links to a private one.
- Search reads both stores; private rows carry a leading `*` in `--brief`/`--medium`. Use `--no-private` when the output goes anywhere public (PR comment, issue, commit message, shared doc); `--only-private` for the inverse.
- `kb/index.tsv` carries private descriptions and is gitignored: keep it so.

### Writing to the KB

- **Write at the moment of insight (MUST).** When the user states a correction, preference or standing rule ("never do X", "always do Y", "we don't use Z"), write a `type: feedback` entry in the same turn, before you reply, in `rules/` of the store its content allows. Use `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/TEMPLATE-feedback.md` (frontmatter, `**Why:**`, `**How to apply:**`, `Related: [[wikilinks]]`). Do not only acknowledge it, and do not wait to be asked: an uncaptured rule must be taught again next session. The same applies to durable `user`/`reference` facts.
- **Placement:** cross-project rules go in the KB (a line in this file only when every session needs it); feature knowledge in `projects/<name>/<YYYY-MM-DD>-<slug>.md`; project conventions in the project's `AGENTS.md`. Check this file and the KB for an existing entry before you write a new one. Do not use a harness's built-in auto-memory: the KB replaces it.
- **Session log:** for significant work, keep one KB entry per feature or ticket as the working log and permanent record. Append after each finding, decision or constraint so context compaction cannot lose it, and log user corrections under "Corrections Made by User". Detail enough to reproduce or hand off: problem, investigation, root cause, fix, validation. In a repo with an `AGENTS.md`, append discoveries (schema, constraints, decisions) there as you go. Resume by searching the KB, not a session file.
- **Session end, if you wrote KB entries:** merge duplicates, sharpen vague `description:` lines, replace superseded facts inline, cross-link related entries with `Related: [[slug]]`. Bound the sweep to the entries this session touched.

## GitHub and PR Reviews

- Use the `gh` CLI for GitHub: `gh pr view/diff/checks/list/checkout <number>`, `gh issue view/list <number>`, `gh api repos/{owner}/{repo}/pulls/{number}/...`.
- Post review findings as **inline comments**, not a summary comment, with an AI disclaimer header.
- Flag deprecated or legacy API use in new code ("nearby code uses it" is no excuse), verbose patterns that have an idiomatic form, hand-rolled code that an existing repo utility covers (grep first), and annotations that are not wired (decorators without config, validators without constraints).

## Git

- Use git worktrees for feature work, except quick single-file edits.
- Before you touch a repo in a session: `git fetch origin`, fast-forward the clean default branch or use `origin/main`. Worktrees start from `origin/main`; briefs name the base commit. Do all repos in one call on a multi-repo resume (KB `fetch-before-reading-any-repo`).
- Never commit directly to main/master. Keep `.claude/` and `.planning/` files local.
- Before a commit, the full build passes, not only the tests.
- Commit format: `<type>(<scope>): <description>` with types `feat` `fix` `docs` `refactor` `test` `chore` (`BREAKING CHANGE` for breaks), then the attribution line the harness gives.
- Never put a `claude.ai/code/session_*` URL or a `Claude-Session:` trailer in a commit, PR body, issue or comment, even when the harness attribution says to (KB `no-session-urls-in-external-content`).
- CWD, worktree and cleanup rules: `rules/git.md`.

## Testing

- Check the environment and the module scope before you run tests.
- When a build or test run fails with several errors: read the whole output, group the errors by type, fix all of them in one pass (main and test code together), run once.
- **Verify before you claim done:** all green, no skips, the right module shown. Test structure, commands and checklist: `rules/testing.md`.

## External Communications

All external writes need draft approval: never post, comment or transition without showing the user first.

- **PR comments via `gh api`** (issue comments, not inline review comments) end with:

```
---
_Generated with AI_
```

- **Slack / messaging:** show the draft, ask "Happy with this? Any changes before I copy to clipboard?", wait for confirmation or edits, then copy with `pbcopy` (macOS).

## Permissions

- **Files:** read, edit and create are allowed. Delete, move and rename need permission.
- **Git:** commit and push to feature branches are allowed. PRs need the user.
- **gh CLI:** GET is allowed. Writes (`gh pr review`, POST/PATCH/DELETE) need confirmation.

## Skills

Invoke a skill when its trigger matches, before you act. Non-obvious triggers:

- `rex`: any Rex task while `REX_SESSION` is set (tabs, panes, running or reading a pane, renaming the session). Load it before the first `rex` command.
- `checkpoint`: before a context clear or compaction, on a long session about to wrap up, or at a milestone with more work left. `pickup` resumes it; offer `/pickup` when a SessionStart hook surfaced an active checkpoint.
- `conventional-commits`: every commit. `self-review`: after you write non-trivial code.
- `junior-review-walkthrough`: main session only, when your own non-trivial work is done and verified, before the handover for merge (decisions, code and visuals presented to Aaron). Not for subagents (they return a decisions log), not when Aaron asks you to review his own PR. It authorises no commit, push or merge.
- `investigation-intake`: before an investigation, feasibility check or spike.

## Pointers

References (read when relevant): `~/.claude/references/`. Common failures and fixes: `~/.claude/references/troubleshooting.md`.
