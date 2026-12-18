# Runbooks

Numbered steps for the tasks that repeat in this repo. Rules and reasons live in the linked docs; this file sequences them. Commands run from the repo root unless a path starts with `~`. A machine's checkout is a clone next to the dotfiles repo, `~/Code/shell/mnemosyne` by default; agents reach it through `~/.config/mnemosyne/home`. A clone at another path works the same, hooks included, because every script finds the repo from its own location.

## Set up a new machine

1. Clone the repo next to the dotfiles repo (the dotfiles installer does this). For another path, or a machine that still has a clone at `~/.agents`, follow [Where mnemosyne lives and how to move it](#where-mnemosyne-lives-and-how-to-move-it) instead. <!-- legacy ~/.agents -->

   ```bash
   git clone <origin> ~/Code/shell/mnemosyne
   ```

2. Optional: set the private KB store (see [Set up the private KB store](#set-up-the-private-kb-store)) and the repos to guard against leaks (see [Add a public repo to the leak guard](#add-a-public-repo-to-the-leak-guard)) before the first install, so one run does all of it.
3. Preview, then install:

   ```bash
   ~/Code/shell/mnemosyne/install.sh --dry-run
   ~/Code/shell/mnemosyne/install.sh
   ```

4. Verify: the output ends with `mnemosyne installed`. Any `WARN` line names a skipped conflict (a failed `schedule` step is only a warning too). Then run `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh never-guess-identifiers --brief`: it prints one row (a listing with no query is not capped by `--limit`).
5. Before `mnemosyne installed`, the owning clone lists each optional per-machine step that is not done, with the command or the section here that does it (no list means all are done; `--dry-run` prints it too, without the private store when `private-url` names one to clone). The reviewer token counts only at `~/.config/agent-evals/claude-token`, the path the scheduled job reads; `AGENT_EVALS_CONFIG_DIR` is ignored here. The steps: [Set up the private KB store](#set-up-the-private-kb-store), the repo list and the judge in [Add a public repo to the leak guard](#add-a-public-repo-to-the-leak-guard), the reviewer token in [Rotate the reviewer token](#rotate-the-reviewer-token) and [Set up semantic search](#set-up-semantic-search).

What the installer links, for each harness that is present:

- Claude Code (`~/.claude`): `CLAUDE.md`, `persona.md`, `settings.json`, `mcp.json`, `README.md`, `agents`, `hooks`, `rules`, `references`, `scripts`, `startup`, `tests`, `workflows`, `skills` and `kb`, plus `~/.mcp.json`. It also creates the empty `sessions`, `learnings`, `logs`, `ideas` and `costs` directories, and installs the hooks plugin `mnemosyne@mnemosyne` with the `claude` CLI (a warning when `claude` is not on `PATH`; `MNEMOSYNE_CLAUDE_BIN` names another binary).
- The unattended reviewer job, for the owning clone: a launchd agent on macOS or a systemd user timer on Linux, both running `kb-learn run --if-due` through the stable symlink. It does nothing without the reviewer token file. See [Schedule the reviewer](#schedule-the-reviewer).
- OpenCode (`~/.config/opencode`): `AGENTS.md`, `settings.json`, `opencode.json`, `skills`, `snippet` and `learnings`. `agents.d` and `extra-skills` are not linked. OpenCode reads the KB through `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh`; `kb/install.sh` also links it to `~/.opencode/kb` when that directory exists.

Pitfalls:

- It is idempotent. It never overwrites or deletes a foreign file or link: a conflict is skipped with a warning. An existing OpenCode `AGENTS.md`, `settings.json` or `opencode.json` that is a plain file is moved aside as `<name>.pre-mnemosyne` first.
- There is no `~/.claude/AGENTS.md` link on purpose. Claude Code also loads `.claude/AGENTS.md` from every ancestor directory including `~`, and `CLAUDE.md` already imports the global file, so the link made it load twice. The installer warns when one exists and leaves it.
- Claude Code is skipped when `~/.claude` does not exist, and OpenCode when neither `~/.config/opencode` nor the `opencode` command exists. Start the harness once, then rerun the installer.
- Without `~/.config/mnemosyne/private-url` the private store is skipped with a warning.

## Where mnemosyne lives and how to move it

The clone sits next to the dotfiles repo, `~/Code/shell/mnemosyne` by default, on every machine (Mac, Omarchy, work laptop): there are no per-machine exceptions. The dotfiles installer clones it; by hand, `git clone <origin> ~/Code/shell/mnemosyne`. `~/.agents` is not mnemosyne's home and may hold anything else (work files, a skills directory). Agents reach the clone through the stable symlink `~/.config/mnemosyne/home`, which `install.sh` keeps pointing at it. <!-- legacy ~/.agents -->

To put the clone somewhere else, or to switch to another clone:

1. Clone it at the new path.
2. Optional: the private store URL and the leak-guard repo list, as in [Set up a new machine](#set-up-a-new-machine), step 2.
3. Preview, then install from that clone (add `--adopt` when another clone already owns the install):

   ```bash
   ~/Code/shell/mnemosyne/install.sh --dry-run
   ~/Code/shell/mnemosyne/install.sh
   ```

4. Verify: the output has `installed from <clone>` and ends with `mnemosyne installed`. `cat ~/.config/mnemosyne/root` prints the clone path (mode 644, one line). `readlink ~/.config/mnemosyne/home` prints the same path. `readlink ~/.claude/CLAUDE.md` points into the clone.
5. Start a new Claude Code session. The first line of the KB context is `mnemosyne root: <clone>`, and the session's shell commands see `MNEMOSYNE_HOME=<clone>`. Check with `echo $MNEMOSYNE_HOME`. The hook still exports `AGENT_HOME=<clone>` too, for tools that read the old name. <!-- legacy agent-home -->

Resolution rules:

- Every script takes the repo from its own location. `MNEMOSYNE_HOME` overrides it when it names a directory that holds `kb/search-kb.sh`; an invalid value is ignored. A valid `AGENT_HOME` still counts when `MNEMOSYNE_HOME` is not valid. The existing overrides (`KB_ROOT`, `KB_PRIVATE_DIR`, `KB_ENTRIES_DIR`, `KB_SEARCH`, `KB_LEARN_*`, `AGENT_EVALS_*`) keep their precedence; only their default moved. <!-- legacy agent-home -->
- The instruction files say `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/...`, so they work with the variable unset: the fallback is the stable symlink. Where a harness does not set `MNEMOSYNE_HOME` (OpenCode, a plain shell), the fallback is enough; no profile export is needed.
- `~/.config/mnemosyne/root` (a text file, for tools that read text) and `~/.config/mnemosyne/home` (a symlink, for the paths agents type) are read by tools outside the repo (the dotfiles update, for one). The installer writes them last, and only when they are absent or already name this clone. A regular file or directory at the `home` path is left alone with a warning.
- A second clone: before it writes anything the installer finds the root that owns the install now: the alias file; else the root that the `~/.claude` links point into; else a clone left at the previous default location that holds `kb/search-kb.sh` (see [Move an existing ~/.agents install to the new location](#move-an-existing-agents-install-to-the-new-location)). When that root is not this clone, the run warns, names both roots and the switch command, and leaves the alias file, the stable symlink, the links and the hooks plugin alone (links that are missing are not created either). A machine with no previous root (a fresh one) is owned by the first clone that installs. Rerunning the owning clone's `install.sh` restores a missing alias file or symlink. <!-- legacy ~/.agents -->
- A dead alias root: the alias file names a path that is no longer a clone, and no other root owns the install. A plain `install.sh` then changes nothing, prints `[ WARN ] the alias file <alias path> names <dead root>, which is not a clone any more: this clone, <ROOT>, changes nothing. To take over the install here: <ROOT>/install.sh --adopt`, and exits 0 (`--dry-run` the same), so a dotfiles update carries on. `<ROOT>/install.sh --adopt` takes the install over: it sweeps the dangling links, migrates and links. The private store of the dead root is not moved. See [Rename migration](#rename-migration).
- A legacy config directory `~/.config/agent-home` that the migration cannot move (a symlink to elsewhere, or a file) makes the live run fail before the child installers start: `[ FAIL ] <old> was not moved to <new>; move it by hand (mv <old> <new> && ln -s mnemosyne <old>) and rerun`. The dry run prints the same text as a `WARN`. The same `FAIL` fires when the `mv` of a plain legacy directory fails. <!-- legacy agent-home -->
- To move the install to the new clone on purpose, run `<clone>/install.sh --adopt`. It writes the alias file and the stable symlink, relinks the links that point into the old root (a link it did not create is never replaced), moves the old root's private store (see the next section) and registers the hooks plugin again from the new clone (it removes the old `agent-home` marketplace first). Preview with `--adopt --dry-run`. <!-- legacy agent-home -->
- A clone path that contains a newline or another control character is refused with exit 2 and nothing is written.
- The evals runner clears `MNEMOSYNE_HOME` (and the old `AGENT_HOME`) for the agent and its scripts (its environment is a whitelist, and the throwaway home holds its own copy of the repo under `home/` of the run). The `kb-learn` reviewer child drops it too. <!-- legacy agent-home -->
- Test: `bash tests/test-relocatable.sh`.

## Move an existing ~/.agents install to the new location

For a machine that has a live clone at `~/.agents` (the old default) or at any other previous root. Run the new clone's installer with `--adopt`; `~/.agents` stays a possible migration source, never a target. <!-- legacy ~/.agents -->

1. Close every running agent session (Claude Code, OpenCode). A session started from the old clone keeps that clone as its root until it ends.
2. Clone the repo next to the dotfiles repo: `git clone <origin> ~/Code/shell/mnemosyne`.
3. Preview: `~/Code/shell/mnemosyne/install.sh --adopt --dry-run`. It prints each link it would move and, when the old root has a private store, `would move the private store <old> to <new>`.
4. Run `~/Code/shell/mnemosyne/install.sh --adopt`.
5. Verify as in the previous section. The private store (`kb/private`, a git clone) is now in the new clone, with its uncommitted edits and untracked files intact. The old clone's `kb/private` is a symlink to it.
6. Near the end, the run prints `left behind: the previous clone <path> ...` when that clone still exists, then the list of optional setup steps that are not done ([Set up a new machine](#set-up-a-new-machine), step 5). Delete that clone yourself once no agent session uses it and you have checked that it holds nothing you need. Deleting it removes only the symlink, never the store. The installer never deletes the clone.

What `--adopt` does with the private store:

- **Order.** The plan comes first: it checks both locations and, when a move is planned, sets `MNEMOSYNE_PRIVATE_FROM` so `kb/install.sh` does not clone a second, fresh store from `private-url`. The three child installers run next. The move comes after they succeed, then the alias file and the stable symlink change hands.
- The old root has `kb/private` as a git clone and the new clone has none: it moves it (`mv` on one filesystem; otherwise a copy to a temporary `kb/private.adopt.*` sibling, a check that the copy matches, then a rename and removal of the old store). Then it puts a symlink at the old root's `kb/private`, so a session that still has the old root writes into the live store and never into a plain directory.
- A killed copy removes its `kb/private.adopt.*` staging directory (it holds part of the private store). A kill that cannot run that cleanup (`SIGKILL`, a power cut) leaves one: git ignores it, and the next `--adopt` removes it.
- Both have one: nothing moves and one `WARN` names both paths. Keep one and merge by hand.
- The old root has none: nothing to move.
- The symlink is already in place (a rerun): nothing to do.
- An installer or the move fails: the run exits non-zero and the old store stays where it was. The alias file and the stable symlink still name the old clone, so the old root still owns the install, although a link in `~/.claude` may already point at the new clone. Fix the cause and rerun `--adopt`.

## Update a machine

The dotfiles repo's `up` command does this through its `mnemosyne/update.sh`. Do it by hand when `up` is not an option.

1. Check the checkout. `update.sh` skips the whole update when `git diff --shortstat` shows unstaged changes to tracked files, and it then skips the private store too. It does not see staged or untracked files.

   ```bash
   git -C ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home} status --short
   ```

2. Fast-forward and reinstall (this also refreshes the reviewer job files when they changed):

   ```bash
   git -C ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home} pull --ff-only
   ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/install.sh
   ```

3. Update the private store, when the machine has one:

   ```bash
   git -C ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private pull --ff-only
   ```

4. Verify: `install.sh` ends with `mnemosyne installed` and no `WARN`. `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/audit-kb.sh` ends with a summary; exit 1 means `MISSING METADATA` or `DUPLICATE SLUG` to fix.

Pitfalls:

- A failed `--ff-only` (local commits) is a stop, not a reason to merge or reset: report it.
- The reinstall is what links new files. On Linux it also relinks skills one by one, so a new skill reaches the machine only through it.
- The KB index (`kb/index.db`) rebuilds by itself on the next search after entries change. Force it with `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh --rebuild-index`.

## Rename migration

The product was called agent-home and is now mnemosyne. The installer moves a machine from the old names to the new ones on its normal run. <!-- legacy agent-home -->

What moves, and who moves it:

- `~/.config/agent-home` becomes `~/.config/mnemosyne`, and `~/.local/state/agent-home` becomes `~/.local/state/mnemosyne`. `install.sh` moves each one and leaves a relative symlink at the old path. <!-- legacy agent-home -->
- The hooks plugin `agent-home@agent-home` becomes `mnemosyne@mnemosyne`. `adapters/claude/install.sh` removes the old marketplace first. <!-- legacy agent-home -->
- The reviewer job gets the new names (`dev.mnemosyne.kb-learn`, `mnemosyne-kb-learn.service`, `mnemosyne-kb-learn.timer`). `kb/kb-learn schedule install` unloads and removes the old job when it carries the old `managed by agent-home` marker. A file with the old name and no marker stays, with a `WARN`. <!-- legacy agent-home -->
- The `~/.claude`, OpenCode and leak-check links point at the same clone, so a link is relinked when its text names the old clone path (it reaches `kb/search-kb.sh` through the compatibility symlink) or a dead path. Other links are left alone. The alias file and the stable symlink are written at the new paths.
- The clone directory `<parent>/agent-home` becomes `<parent>/mnemosyne`. The dotfiles update does this (`mnemosyne/rename.sh`) and leaves a symlink at the old path. It skips the move when the clone is dirty or the target exists. It also rewrites an origin URL that names `aaron-vaz/agent-home`. <!-- legacy agent-home -->
- You rename the GitHub repo in the web UI. The old URLs redirect.
- Unchanged: `~/.local/share/agent-kb`, `~/.cache/agent-kb`, `~/.config/agent-evals`, `AGENT_EVALS_*` and `KB_*`.

It runs on the normal update path (`up`, or `install.sh`). It is idempotent. It moves and never deletes. `install.sh --dry-run` prints `would move <old> to <new> and leave a symlink`.

Verify after the run:

1. The output ends with `mnemosyne installed`.
2. `cat ~/.config/mnemosyne/root` prints the clone path. `readlink ~/.config/mnemosyne/home` prints the same path.
3. `readlink ~/.config/agent-home` prints `mnemosyne`. <!-- legacy agent-home -->
4. `claude plugin list` shows `mnemosyne@mnemosyne` enabled.
5. `kb/kb-learn schedule status` shows the job. On macOS, `launchctl list | grep kb-learn` shows only `dev.mnemosyne.kb-learn`.
6. A new Claude Code session prints `mnemosyne root: <clone>` as the first KB context line.

What the run leaves behind:

- While a compatibility symlink or the old plugin cache exists, every run prints `left behind by the rename to mnemosyne (nothing is deleted):` and one line for each item. The items are the two symlinks (`<old> -> mnemosyne: a compatibility symlink; readers of the old name still work through it`) and the orphaned plugin cache of the old plugin (`safe to delete once the mnemosyne plugin loads`). <!-- legacy agent-home -->
- Delete them yourself later, when no tool reads the old paths. The installer never does.

Edge cases:

- Both `~/.config/agent-home` and `~/.config/mnemosyne` are real directories: one `WARN` (`both <old> and <new> exist: nothing was moved; merge them by hand and remove the old one`). Nothing moves. The same rule holds for the state directory. <!-- legacy agent-home -->
- A migration that stopped halfway (the new directory exists, the old one is gone, no link) counts as migrated. A rerun does not make the old-path link, because no signal tells this state from a fresh machine.
- The alias file names a path that is no longer a clone: a plain `install.sh` stops and asks for `--adopt` (see [Where mnemosyne lives and how to move it](#where-mnemosyne-lives-and-how-to-move-it)).

Rollback:

The code before the rename does not know the new job or the new plugin, so you remove them first.

1. In the clone, before you check out the old code: `kb/kb-learn schedule uninstall`. Skip it and `dev.mnemosyne.kb-learn` stays loaded beside the old job, so every review runs twice and costs money.
2. For each moved directory: `rm ~/.config/agent-home`, then `mv ~/.config/mnemosyne ~/.config/agent-home`. Do the same for `~/.local/state`. <!-- legacy agent-home -->
3. If the dotfiles update moved the clone: `rm <parent>/agent-home && mv <parent>/mnemosyne <parent>/agent-home`. If it rewrote the origin URL, set it back with `git remote set-url origin <old url>`. <!-- legacy agent-home -->
4. Remove the new plugin: `claude plugin uninstall mnemosyne@mnemosyne`, then `claude plugin marketplace remove mnemosyne`.
5. Switch to the commit before the rename on a branch, not a detached head: `git switch -c rollback <sha>`. Run `install.sh`.
6. The dotfiles `up` pulls with `--ff-only`. When the rollback ends, run `git switch main`.
7. If the old plugin is missing afterwards: `claude plugin marketplace add <clone>` and `claude plugin install agent-home@agent-home`. <!-- legacy agent-home -->

Kept until a later cleanup:

- The hook exports `AGENT_HOME` beside `MNEMOSYNE_HOME`. <!-- legacy agent-home -->
- The old-path symlinks and the legacy read fallbacks in the scripts.
- `AGENT_HOME_LEAK_CHECK=skip` still works and prints a deprecation line (use `MNEMOSYNE_LEAK_CHECK=skip`). <!-- legacy agent-home -->

## Move a machine from the dotfiles layout

For a machine on the old layout: `~/.agents` a plain directory and the configs linked into the dotfiles repo. Run it from a clone of this repo that is not at `~/.agents`. <!-- legacy ~/.agents -->

1. Preview:

   ```bash
   ./cutover.sh --dry-run
   ```

2. Run it:

   ```bash
   ./cutover.sh
   ```

   Options: `--source <git url or path>` (default: origin of this clone), `--old-root <dir>` (default: derived from `~/.claude/settings.json`), `--skip-claude-check` (skip the headless `claude` hook check).
3. Verify: the script's own verify step passes. `~/.agents` is the legacy path the cutover leaves the clone at, not where the clone lives now: to move to the one install location, follow [Move an existing ~/.agents install to the new location](#move-an-existing-agents-install-to-the-new-location) from a sibling clone.
4. Undo, if needed, with the meta directory the cutover printed (`~/.agents-cutover-<timestamp>/`):

   ```bash
   ./rollback.sh <meta-dir> --dry-run
   ./rollback.sh <meta-dir>
   ```

Pitfalls:

- Nothing is deleted. The old `~/.agents` moves to `~/.agents.pre-move-<timestamp>`, per-machine state is copied into the clone, and the retargeted links are recorded in the meta directory. <!-- legacy ~/.agents -->
- On a verify failure the script prints the rollback command and exits non-zero. It does not roll back by itself.
- `rollback.sh` moves the new `~/.agents` to `~/.agents.failed-<timestamp>` and restores the backup. It refuses if the backup is gone. <!-- legacy ~/.agents -->
- Test changes to either script with `bash tests/test-cutover.sh` (fake homes). Never try them against the real home.

## Set up the private KB store

The private store is a separate git clone at `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private`. It is gitignored here and never enters this repo. Per-machine config sits in `~/.config/mnemosyne/`.

1. With an existing store, write its git URL and let the installer clone it:

   ```bash
   mkdir -p ~/.config/mnemosyne
   echo '<private-store-git-url>' > ~/.config/mnemosyne/private-url
   ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/install.sh --dry-run
   ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/install.sh
   ```

2. Without a store yet, make one in place. Use the same tree as the public store ([kb/AGENTS.md](../kb/AGENTS.md)) and give it its own `AGENTS.md` with the project-folder table:

   ```bash
   git init ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private
   mkdir -p ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private/rules ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private/projects ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private/archive
   ```

   Add a remote that is private, then commit and push from that clone.
3. Verify:

   ```bash
   git -C ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private remote -v
   ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh --only-private --brief    # lists every private entry; empty for a new store
   ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/audit-kb.sh --only-private
   ```

Pitfalls:

- An existing `kb/private` is left alone, even when it is not a clone. A missing or empty `private-url` skips the store with a warning.
- Commit and push the private store from its own clone. This repo cannot track it, and a public entry never links to a private one.
- The private store also holds `leak-patterns.txt` (see [Add a leak pattern](#add-a-leak-pattern)). Never copy private content into this repo.

## Add a skill

1. Create `skills/<name>/SKILL.md`. Follow a neighbouring skill and track it.
2. Installer-managed skills (`aws-*`, `amazon-bedrock`, `launch-with-aws`, `signing-in-to-aws`, `synced/`, `.trash/`) share `skills/` but are ignored by name in `.gitignore`. Add any new installer-written skill name there.
3. On Linux, run `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/install.sh` so `adapters/claude/link-skills.sh` links it. On macOS the whole `skills` directory is one link, so nothing more is needed.
4. OpenCode skills live in `adapters/opencode/skills/<name>/`, which the OpenCode installer links. Nothing links `adapters/opencode/extra-skills/`: three of its skills share a name with one in `skills/`, so link one by hand if you need it (see `adapters/opencode/README.md`).
5. Verify: `bash tests/test-gitignore.sh`, and `ls ~/.claude/skills/<name>/SKILL.md`.

## Add a KB entry

1. Pick the store and folder with the table in [kb/AGENTS.md](../kb/AGENTS.md). Unsure: `kb/private/`.
2. Copy `kb/TEMPLATE-feedback.md` (types `feedback`, `user`, `reference`, `preference`) or `kb/TEMPLATE.md` (types `project`, `knowledge`, `plan`). The slug is the file name minus `.md`. It must be unique across both stores, archive included.
3. Fill the flat frontmatter (`name`, `description`, `type`, `tags`, `status`). Nested or block metadata makes the parsers skip the entry. Keep `description` under 300 characters: it is the routing text of every `--brief` row.
4. Verify:

   ```bash
   ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/audit-kb.sh --no-private    # public entry; use --only-private for a private one
   ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh <slug> --full
   ```

   The audit must exit 0, and the search must print the entry.

Pitfalls: `critical: true` injects the description at every session start, so keep it rare. A public entry names no employer, private product, internal host or person (see the leak guard below).

## Audit and prune the KB

1. Audit both stores. The default is a dry run:

   ```bash
   ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/audit-kb.sh
   ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/audit-kb.sh --no-private    # or --only-private
   ```

   It exits 1 only for `MISSING METADATA` and `DUPLICATE SLUG`. The other findings are warnings: `LONG DESCRIPTION`, `INVALID CRITICAL`, `NESTED SCHEMA`, `UNTAGGED`, `UNFILED`, `MISFILED`, `STALE`, `PRUNE CANDIDATE` and the mandatory-context `WARN`. Unknown flags are ignored without a message.
2. Expire: `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/audit-kb.sh --apply` sets `status: stale` on every active `project`, `knowledge` or `plan` entry whose `expires:` date has passed, and logs it to `kb/audit-log.txt`. It edits with `sed -i.bak` and removes the backup, so it works with BSD and GNU sed. Evergreen types (`feedback`, `user`, `reference`, `preference`) never expire.
3. Prune: the audit never deletes. A stale entry 90 days past its `expires:` date is a `PRUNE CANDIDATE`. Retire it with `git mv` to the same path under `archive/` of its store, in the repo that holds it (public: this repo, private: the private clone). Never rename it. Delete one only when the owner says so.
4. Merge duplicates: fold the content into the entry that stays, fix every `[[duplicate-slug]]` link (`grep -rn '\[\[<slug>\]\]' kb/entries ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private`), then `git rm` the other file. Archiving does not clear a duplicate: archived slugs count.
5. Reindex: the keyword index (`kb/index.tsv`, `kb/index.db`) is generated, gitignored and rebuilt on the first search after a change. Force it with `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh --rebuild-index`. The semantic index is separate: `search-kb.sh --rebuild-semantic` (see [Set up semantic search](#set-up-semantic-search)).
6. Verify: the audit exits 0, and `git status --short` shows only the entries you changed (index files are ignored).

## Add a KB action route

A route maps a shell action to feedback entries that the reminder hook shows. Actions: `review`, `pr-create`, `pr-merge`, `gradle`, `test-other`.

1. Confirm the entry exists and is `type: feedback`, `status: active`: `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh <slug> --brief`.
2. Public slugs go in `kb/action-routes.json` (tracked). Slugs of private entries go in `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/action-routes.local.json` (per machine, ignored); it replaces the whole list of each action it names.
3. Never map by broad tags: map reviewed entries by slug.
4. Verify: `bash adapters/claude/tests/kb-action-reminder-mechanical.sh` from an installed home.

## Set up semantic search

Optional. Needs `uv`.

1. `kb/setup-semantic.sh`. It is safe to rerun. It builds a venv and downloads about 64 MB of model weights.
2. `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh --rebuild-semantic`. The first build takes minutes.
3. Verify: `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh --hybrid "a question in your own words"` returns passages. Exit 3 means the backend is missing, and exit 4 means the index needs the rebuild.

Overrides, paths and removal: [kb/README.md](../kb/README.md) ("Semantic search").

## Edit global instructions

1. `global/AGENTS.md` and `global/persona.md` are the always-loaded text for Claude Code. Edit them there.
2. `global/` stays harness-neutral. Claude-only text (the delegation rules) lives in `adapters/claude/CLAUDE.md`, which imports the global files with the relative `@../../global/AGENTS.md` and `@../../global/persona.md`. Keep the imports relative: they resolve against the symlink target.
3. OpenCode does not import `global/`. `~/.config/opencode/AGENTS.md` links to `adapters/opencode/AGENTS.md`, a separate file. Edit it too when a rule applies to both harnesses.
4. Verify: `bash tests/test-install.sh` (it checks that the `CLAUDE.md` imports resolve).

## Add or change a Claude Code hook

Details: [adapters/claude/README.md](../adapters/claude/README.md) (hook table) and `adapters/claude/references/hooks.md` ("Hook Input Contract").

1. Put the script in `adapters/claude/hooks/<name>.sh`. It reads the tool payload as JSON on stdin; it does not read `CLAUDE_*` variables. 2. Wire it in the plugin, `adapters/claude/plugin/hooks/hooks.json`, under its event and matcher, with the command `"${CLAUDE_PLUGIN_ROOT}"/../hooks/<name>.sh`.
3. Add a mechanical test `adapters/claude/tests/<name>-mechanical.sh` and a row in the README hook table.
4. Verify: `python3 -m json.tool adapters/claude/plugin/hooks/hooks.json > /dev/null`, then `bash adapters/claude/tests/<name>-mechanical.sh`. A running session picks the change up on `/reload-plugins` or at its next start.

Pitfalls:

- The hooks ship as the `mnemosyne` plugin, not in `settings.json`, so a machine whose `settings.json` is not linked (Omarchy writes its own) still gets them. The marketplace is the repo root (`.claude-plugin/marketplace.json`) and the plugin loads in place from the clone: a pull needs no `claude plugin update`. Plugin hooks do not run under `claude --bare`, or when a project sets `enabledPlugins` `"mnemosyne@mnemosyne": false`.
- `~/.claude/hooks` and `~/.claude/tests` are links into `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/adapters/claude`. The tests run against the installed home and `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb`, not against a development clone.
- The commit gate `hooks/run-claude-config-tests.sh` runs every `~/.claude/tests/*.sh` before a `git commit` that stages files under `adapters/claude/`, and denies the commit when one fails.

## Add a public repo to the leak guard

1. Append the absolute repo path to `~/.config/mnemosyne/public-repos` (one per line, `#` comments, no relative paths).
2. Preview and install the `pre-push` hook. Add `--chain` if the repo already has its own `pre-push` hook:

   ```bash
   kb/leakcheck/leakcheck-install install --dry-run
   kb/leakcheck/leakcheck-install install
   ```

3. Set up the judge, optional but advised: write `~/.config/mnemosyne/leak-check.json` (`{"harness": "claude", "model": "<model>", "timeout_seconds": 120}`). Without it the hook asks y/N whenever the judge cannot run.
4. Verify: `kb/leakcheck/leakcheck-install status` says `installed` for the repo.

Pitfalls:

- `install.sh` runs the install step when `public-repos` exists.
- Moving mnemosyne leaves a dangling link, and git skips a hook it cannot run, so the push passes unchecked. Run `status`, then `install`, to relink.
- Employer, product and host names go in the private patterns file, never in this repo.

## Read a leak check block

1. Read the hit: `BLOCK [builtin:<name>] <short sha> <path>:<line>: <matched text>`, `BLOCK [private pattern #N] ...` (line N of the private file), or a configuration or judge message. The table of messages is in [kb/leakcheck/README.md](../kb/leakcheck/README.md) ("Failure modes").
2. Fix the content in the commit that added it. For commits not pushed yet, `git commit --amend`, or `git reset --soft <base>` and a new commit, removes the line from history. A later commit that deletes it does not: the hook scans every new commit.
3. Check the files before pushing: `python3 -I kb/leakcheck/leakcheck.py scan-files <path>...` exits 1 on a block.
4. A `BLOCK` on an e-mail that is safe to publish: see [Allow an e-mail address](#allow-an-e-mail-address). A `BLOCK` on a session-URL or session-trailer rule that a file quotes on purpose: see [Allow rule text in a file](#allow-rule-text-in-a-file). `WARN` lines never stop a push.
5. Push again. Never push with `--no-verify`. The bypass `MNEMOSYNE_LEAK_CHECK=skip` is for a human who has read the hit and knows it is a false positive; an agent never uses it.
6. `BLOCK judge material is N bytes, more than 8 judge calls of 200000 bytes`: the push needs more than 8 judge calls (more than about 1.6 MB of added lines, paths and messages), so no call was made. Push fewer commits at a time (`git push origin <sha>:<branch>`, oldest first). Otherwise a human reads the diff and uses the bypass from step 5.

## Add a leak pattern

A built-in pattern ships with the repo and applies on every machine. A private pattern applies on one machine and names things the repo must not contain.

Built-in:

1. Add a line to `kb/leakcheck/builtin-patterns.txt`: severity (`block` or `warn`), name and a Python regex, separated by tabs. Write the regex with character classes so the file does not match itself.
2. Add a case to `tests/test-leakcheck.sh`. Build the leaky fixture at run time from split strings, as the file does for the others, so the test file does not match the pattern.
3. Add a row to the "Built-in classes" table in [kb/leakcheck/README.md](../kb/leakcheck/README.md).
4. Verify: `bash tests/test-leakcheck.sh`, and `python3 -I kb/leakcheck/leakcheck.py scan-files kb/leakcheck/builtin-patterns.txt tests/test-leakcheck.sh` exits 0.

Private (this machine only):

1. Append one Python regex per line to `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private/leak-patterns.txt` (`#` comments). Patterns match case-insensitively. Every private pattern blocks. Never write the pattern text into this repo, a commit message or a report.
2. Verify with a scratch file that holds a string the regex must match: `python3 -I kb/leakcheck/leakcheck.py scan-files <scratch file>` exits 1 with `BLOCK [private pattern #N]`. An invalid regex blocks with `private pattern #N is not a valid regex`.

## Allow an e-mail address

Author, committer and tagger addresses, and any address in added text, must be on the allowlist or the push blocks.

1. Add the address (or `@domain` for a whole domain) to `~/.config/mnemosyne/leak-check-emails`: one per line, `#` comments, matched case-insensitively and exactly.
2. Only do this for an address that is safe to publish. Otherwise change the identity (`git config user.email <noreply address>`) or remove the address from the text.
3. Verify: push again, or `python3 -I kb/leakcheck/leakcheck.py scan-files <file>`.

The built-in allowlist (`noreply@anthropic.com`, `noreply@github.com`, `*@users.noreply.github.com`, `example.com`, `example.org`, `example.net`, and the `.invalid`, `.test` and `.example` suffixes) needs no entry.

## Allow rule text in a file

A file that quotes the session-URL or session-trailer rule on purpose (a rule file, a hook, a test) blocks a scan of its content.

1. Add one line to `kb/leakcheck/rule-text-allowlist.txt`: the exact repo path, a space, and `session-url` or `session-trailer`. No globs, no directories, no leading `./`.
2. Only these two pattern names work. A secret, an e-mail or an IP address can never be listed. The entry covers that file's content only: its path, commit messages and headers still block.
3. A line that is malformed, or names another pattern, stops every push and scan (fail closed).
4. Verify: `python3 -I kb/leakcheck/leakcheck.py scan-files <path>` exits 0, and `bash tests/test-leakcheck.sh` passes.

Details: [kb/leakcheck/README.md](../kb/leakcheck/README.md) ("Rule-text allowlist").

## Add a leak check harness adapter

The judge calls a harness through `kb/leakcheck/adapters/<harness>.sh`.

1. Copy `kb/leakcheck/adapters/claude.sh` to `kb/leakcheck/adapters/<harness>.sh` and make it executable. The name matches `^[a-z0-9][a-z0-9-]*$`.
2. Keep the contract: prompt on stdin, raw model text on stdout, `LEAKCHECK_MODEL` in the environment, an empty temporary directory as the working directory. Exit 0 on success, 127 when the binary is missing, anything else is an error that blocks. Give the model no tools, and print nothing from the harness's stderr.
3. Try it: `python3 -I kb/leakcheck/leakcheck.py judge --harness <harness>` with sample material on stdin. This makes a real model call.
4. Add offline cases to `tests/test-leakcheck.sh` (it uses `tests/fake-harness.sh`), and run it.
5. Set `"harness": "<harness>"` in `~/.config/mnemosyne/leak-check.json`.

Full contract: [kb/leakcheck/README.md](../kb/leakcheck/README.md) ("Add a harness adapter").

## Add an eval case

1. Create `kb/evals/cases/<name>/` with `prompt.txt` and an executable `check`. Add an executable `setup` and `fixtures/` if the case needs files. Copy a neighbour (`discovery-index` is a small one).
2. Ask for facts the model cannot guess (names, paths and versions that exist only in the fixtures), and grade effects, not how the reply describes them. Keep `/.claude/hooks/` out of `prompt.txt`.
3. Grade by hand against a sample answer, with no model call:

   ```bash
   try=$(mktemp -d) && printf '%s\n' '<a sample answer>' > "$try/answer.txt"
   EVAL_ANSWER="$try/answer.txt" EVAL_RUN="$try" kb/evals/cases/<name>/check "$try"
   ```

   Exit 0 is PASS, 1 is FAIL, and the first output line is the reason. Anything else is INVALID. Try a good answer and a bad one. A check that needs `EVAL_HOME` or other variables takes them from the table in [kb/evals/README.md](../kb/evals/README.md) ("Add a case").
4. Verify: `kb/evals/evals.py list` shows the name, and `python3 -B -m unittest discover -s kb/evals/tests` passes (the suite needs a commit: it reads `HEAD`).
5. Then run the case for real, as in the next runbook.

## Run the evals

Real runs call the model and cost money. Ask the owner before the first one on a machine, and never run them in an automated loop.

1. Set up once per machine. The token and config live in `~/.config/agent-evals`, outside the repo. The `claude` harness needs `python3` 3.10+, `claude`, and a sandbox backend: `sandbox-exec` on macOS, or bubblewrap on Linux.

   ```bash
   claude setup-token                                   # prints a long-lived token
   mkdir -p ~/.config/agent-evals
   (umask 077; cat > ~/.config/agent-evals/claude-token)   # paste the token, then Ctrl-D
   kb/evals/evals.py setup claude --model <model>
   ```

2. Commit what you want tested. A run tests the committed `HEAD`, not the working tree. Cases and fixtures are read live.
3. Run the canary, then one case with one run:

   ```bash
   kb/evals/evals.py canary
   kb/evals/evals.py run --case <name> --runs 1
   ```

   A full default run is 2 canaries and 24 agent runs (4 cases, 2 arms, 3 runs), each capped at USD 0.50. A canary plus one case on a small model is a few cents.
4. Read the result: the summary table is on stdout. The JSON goes to `~/.config/agent-evals/results/<UTC stamp>-<harness>-<model>.json`. Exit 0 means the run completed, and a FAIL case is in the results, not the exit code. Exit 3 is a tripwire, 4 a failed canary. A directory of a failed run is kept, and its path is printed.
5. Verify the sandbox backend without cost with the offline suite: `python3 -B -m unittest discover -s kb/evals/tests`. From a Mac with Docker, `kb/evals/tests/linux-docker.sh` runs the Linux (bubblewrap) backend.

Pitfalls: `bash`, `git`, `jq` and `python3` must resolve outside your home (a pyenv shim stops the run). Kept run directories are not scrubbed: delete them when done. Isolation, flags and exit codes: [kb/evals/README.md](../kb/evals/README.md).

## Add an eval harness adapter

1. Copy `kb/evals/adapters/fake.py` (the offline example) to `kb/evals/adapters/<harness>.py`. The name matches `[a-z][a-z0-9_]*`.
2. Implement the contract in the table in [kb/evals/README.md](../kb/evals/README.md) ("Add an adapter"): `NAME`, `REQUIRES_SANDBOX`, `load_secrets`, `API_PROXY`, `prepare`, `install`, `strip`, `agent_executables`, `sandbox_read_allow`, `build_command`, `parse_result`, `version`, `canary_hook_evidence`. Write in the run directory only through `safefs.py`.
3. Test it offline first, with a test beside the others in `kb/evals/tests/`.
4. Verify: `python3 -B -m unittest discover -s kb/evals/tests`. Then `kb/evals/evals.py canary --harness <harness>` (a real run, with cost).

## Search past sessions

`kb/kb-learn` searches the transcripts of past agent sessions on this machine. Details: [kb/learn/README.md](../kb/learn/README.md).

1. Index: `kb/kb-learn index`. It reads only new or changed transcripts. Exit 2 lists unreadable files (an unknown format): do not ignore it.
2. Search: `kb/kb-learn search "words or \"a phrase\"" [--project X] [--since 2026-01-01] [--role user] [--include-machine] [--limit 20]`. Default hits are assistant turns and user turns the person wrote; `--include-machine` adds agent reports, notifications and command output.
3. Read: `kb/kb-learn show <session prefix> --turn <N> --context 3`, with the prefix and turn from a hit.
4. Check: `kb/kb-learn status` shows the counts, the last index time and the state dir.

State lives in `~/.local/state/mnemosyne/learn` (override: `KB_LEARN_STATE`), outside the repo, mode 700. The output is private conversation text: never paste it into a commit, PR, issue, doc or public KB entry. Keep only a generic lesson, written as a rule.

## Review a session and read proposals

`kb/kb-learn propose` asks a headless model to find corrections, standing preferences and durable facts in one indexed session and stages them as proposals. It costs tokens (capped at USD 0.50 a session). Details: [kb/learn/README.md](../kb/learn/README.md) ("Reviewer").

1. One-time: the setup-token file of the eval runner must exist at `~/.config/agent-evals/claude-token` with mode 600 ([kb/evals/README.md](../kb/evals/README.md)). Without it the command exits 2 before it starts `claude`.
2. Index: `kb/kb-learn index`. Find a session id with `kb/kb-learn search` (the id prefix is the first column).
3. Check the input first: `kb/kb-learn propose <session prefix> --dry-run | less`. It prints the transcript text of the user message (not the system prompt, and with different random delimiters on each call) and calls nothing. The sizes go to stderr. The output is private conversation text.
4. Review: `kb/kb-learn propose <session prefix> [--model M] [--force]`. Sessions with fewer than 3 human turns are skipped; a reviewed session is not sent again without `--force`. Exit 2 with one line means a runner, schema, token, file system or lock problem ("another review is running": wait for the other run) and nothing was recorded. Evidence quotes need at least 5 words and 25 characters. The message also carries an EXISTING RULES block: the slug and description of your live feedback entries, private ones included, so the model does not re-propose them. The config key `existing_rules_chars` in `~/.config/mnemosyne/learn.json` (default 20000, 0 turns the block off) caps it; `--dry-run` shows it.
5. Read: proposals are `~/.local/state/mnemosyne/learn/proposals/<session id>/<n>.json` (or under `KB_LEARN_STATE`); `kb/kb-learn status` shows `proposals_pending`. Open one with `python3 -m json.tool <file>`. Fields: `kind` (`new`, or `update` of `existing_slug`: the model named it and the code found the entry, or the slug, title or description matched an entry; `dup_suspect: true` means the description overlapped an existing one by 0.5 or more, so read the existing entry before you write a new one; `dedupe_note` says `existing_slug_unverified` when the model named an entry that does not exist), `suggested_store`, `leak_flag` and `leak_reasons` (true means a leak pattern matched, the text has non-ASCII characters, or the private patterns file is missing, and `propose` warned: keep it private; the flag is best effort, so check any entry you publish yourself), `evidence` (turn numbers and quotes; check them with `kb/kb-learn show <session prefix> --turn <idx> --context 2`, using `idx`).
6. List and read: `kb/kb-learn review` (or `review list [--json]`) shows the pending proposals with their ids (`<first 8 of the session id>-<n>`); `kb/kb-learn review show <id>` prints the full text and the evidence quotes with turn numbers, and for an update the slug of the existing entry. A staged file that is not valid (edited by hand, an unknown key) is listed on stderr and exits 2: fix or delete it. The second column is the judge's verdict (see [Read the judge's verdicts](#read-the-judges-verdicts)). Check the evidence against the session, and for an update read the existing entry first.
7. Accept: `kb/kb-learn review accept <id>` writes a new private entry to `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/private/rules/<slug>.md` (with a `Source:` line) or, for an update, appends an `## Addition (kb-learn, <date>)` section to the existing entry and changes nothing else. It exits 2 when the slug exists in either store, a path is not inside the store, or the entry to update is missing. `--store public` is only for a clean, generic rule: the proposal must not be leak-flagged, a fresh leak scan must pass, and you answer `y` at the `Publish to the PUBLIC store? [y/N]` prompt in a terminal (any other answer, an empty line or EOF exits 1 and writes nothing). A run without a terminal cannot publish: it exits 2. A human at a pty is the intended gate, and an agent must never script it. The prompt first prints the full entry text (or the addition) so you read what you publish. If an accept is cut short, run it again: it clears a leftover staged file when the decision is recorded, and refuses an update that already holds the addition (then `reject` the proposal). It also refuses when the two store folders overlap. The command never runs git: commit and push the private store by hand, and let the leak hook check the public store on push.
8. Reject: `kb/kb-learn review reject <id> [--reason "why"]` removes the proposal and remembers its slug and description, so `propose --force` on the same or a similar session does not bring it back (`rejected_before` in the `--json` result). A rejected update remembers only its description, not the rule's slug. `kb/kb-learn review rejected` lists the records and `kb/kb-learn review forget <id> [--time TIME]` removes one, so a reject can be undone. `kb/kb-learn status` shows `proposals_pending`, `proposals_accepted` and `proposals_rejected`.
9. Never paste a quote or a proposal into public content.

The model can only produce proposal text: it has no tools, and its output is schema-checked and quote-verified before anything is written. A dropped proposal (`dropped` in the output) had a quote that is not in the named human turn.

## Read the judge's verdicts

A second model (`judge_model`, default `opus`, never the reviewer's model) annotates each staged proposal. It never accepts, rejects or edits one: you still decide. It runs inside `kb-learn run` and by hand with `kb/kb-learn judge [ID ...|--unjudged|--all] [--dry-run]`. Details: [kb/learn/README.md](../kb/learn/README.md) ("Judge").

1. Read the verdict column in `kb/kb-learn review list`: `keep` (read it as before), `revise` (the idea is fine, the text overstates the evidence), `unjudged` (no judgment yet or it failed) and `drop`.
2. Drops are hidden. The last line `N filtered (review list --filtered)` says how many. Read them with `kb/kb-learn review list --filtered` (reason and the entry it points to). Open one with `kb/kb-learn review show <id>`: the note and the confidence say why. A wrong drop costs more than a wrong keep, so skim this list now and then. `review accept <id>` and `review reject <id>` still work on a drop.
3. A `revise` verdict: `review show <id>` prints the revision text under `judgment revision`. To write that text instead of the proposal's, run `kb/kb-learn review accept <id> --revision`. It checks the text again and exits 2 with nothing written when the stored revision is missing, stale or invalid. A plain `accept` writes the original text.
4. `judgment: stale (proposal restaged)` means the proposal was staged again after it was judged: the old judgment is ignored. Judge it again with `kb/kb-learn judge <id>`.
5. A judgment leak flag (`judgment leak: true`, or `judge_leak` in the list) blocks a public accept like the reviewer's `leak_flag`. The proposal can still go to the private store.
6. Everything is `unjudged`: `kb/kb-learn status` shows `proposals_unjudged`. Likely causes: `judge_enabled` is false, the run hit its spend or time cap (`run.log` has `judge-skipped reason=spend` or `time-cap`), the judge model failed (`judge-fail ... kind=`), or the token was refused (`auth_failed` in `status`; replace the token). Run `kb/kb-learn judge --dry-run` to see the calls and the worst-case spend, then `kb/kb-learn judge`. A proposal that failed `judge_max_attempts` times (default 3) stays unjudged; judge it by id to try again. Nothing is lost while it is unjudged: the proposal is listed in full.
7. `kb/kb-learn status --line` (the session-start hook) counts only the proposals that are not filtered.
8. `kb/kb-learn judge --all` and `--unjudged` refuse (exit 1) when their worst-case spend is above `run_max_usd`; the message and `--dry-run` print the `--max-usd N` that allows it. `review list --json` prints `{"items": [...], "filtered": N}`.
9. Upgrade: a `learn.json` with `"model"` in the judge's family (for example `"model": "opus"` with the default `judge_model` `opus`) now exits 2 for every command that loads the config, and the scheduled `run --if-due` stops reviewing. `kb/kb-learn status` prints `config: invalid (...)`. Fix it by setting `judge_model` to another family (`sonnet`, `haiku` or `opus`) or by changing `model`.

## Run the reviewer unattended

`kb/kb-learn run` reviews the oldest quiet unreviewed sessions on its own, within time and spend limits, and stages proposals. It never accepts one: you still run `review`. It costs tokens (worst case USD 2.50 a run by default; the CLI shows no real cost). Details: [kb/learn/README.md](../kb/learn/README.md) ("Unattended run"). The installer registers a launchd agent or a systemd user timer that calls `kb/kb-learn run --if-due` ([Schedule the reviewer](#schedule-the-reviewer)); these steps are for poking it by hand.

1. See what a run would do, with no model call and no change: `kb/kb-learn run --dry-run`. It prints whether a run is due (and why not), the token state, the candidate count, why sessions were left out and the sessions it would review.
2. Run now, ignoring the interval and the backoff: `kb/kb-learn run [--max-sessions N] [--verbose]`. `--if-due` is the same call with the guard on: it exits 0 and prints nothing when it is not due, locked or without a token. One line is printed only when something was proposed.
3. Read the log: `~/.local/state/mnemosyne/learn/run.log` (or under `KB_LEARN_STATE`; the previous 200 KB is `run.log.1`). One line per event: time, event, session prefix, counts. Events: `run-start`, `candidates`, `session-ok`, `session-failed`, `stop`, `run-end`, `run-failed`, `auth-failed`, `no-token`, `token-notified`, `notify-macos-failed`, `notify-linux-failed`, `notify-ha-failed`.
4. Check the state: `kb/kb-learn status` shows `last_run`, `next_due`, `consecutive_failures`, `auth_failed` and `failed_permanently`. `kb/kb-learn status --line` is the one-line hook form.
5. Read the proposals: [Review a session and read proposals](#review-a-session-and-read-proposals), step 6 on.
6. Auth failure (`auth_failed: yes`, exit 2 "the token was refused"): [rotate the token](#rotate-the-reviewer-token), which replaces `~/.config/agent-evals/claude-token` (mode 600) and starts the expiry record again. The marker clears itself when the file's mtime changes, and the next `run --if-due` runs at once. Do not edit `run-state.json`. Touching the file without a new token only repeats the failure.
7. Backoff (`consecutive_failures` above 0, `next_due` in the future): fix the cause named in `run.log` (a timeout, the network, a bad state file), then run `kb/kb-learn run` without `--if-due`. A clean run resets the count.
8. A failed session (`failed_permanently` in `status`, 3 bad model answers): try it by hand with `kb/kb-learn propose <session prefix> --force`. A `run` does not retry it. A valid review records the session, and `status` stops listing it.
9. A run that was killed leaves `last_run: ... (running)`; every finished session is already recorded, and the next run continues. "another run is active" means a live run holds `.run.lock`: wait for it.

## Schedule the reviewer

`install.sh` registers the unattended run on every machine, so a machine gets it with no extra step. The token file is the only per-machine switch: with no `~/.config/agent-evals/claude-token`, `kb/kb-learn run --if-due` exits 0 and prints nothing. The job then makes no reviewer call and spends nothing, but each firing still creates the state dir and `.run.lock` and writes one small `no-token` line to `run.log` (the 200 KB rotation caps it). Details: [kb/learn/README.md](../kb/learn/README.md) ("Schedule").

What gets installed (only the owning clone writes it, after the stable symlink; `--adopt` also writes it, so missing files appear and current files stay unchanged):

- macOS (`launchctl` on PATH): `~/Library/LaunchAgents/dev.mnemosyne.kb-learn.plist`. It runs `~/.config/mnemosyne/home/kb/kb-learn run --if-due` at load and every hour on the hour (`StartCalendarInterval` `{Minute: 0}`, `ThrottleInterval` 600), at background priority, with output to `/dev/null` (the run keeps its own `run.log`). `launchd.plist(5)` says a `StartCalendarInterval` job starts "the next time the computer wakes up" and that intervals missed during sleep "will be coalesced into one event upon wake from sleep": that is the "run when the machine wakes" trigger. The same page says a missed `StartInterval` firing is lost, so the job does not use it. This rests on the man page and has not been verified on a real wake. The file is loaded with `launchctl bootstrap gui/<uid>`.
- Linux (`systemctl` on PATH and a reachable user manager): `~/.config/systemd/user/mnemosyne-kb-learn.service` (oneshot, same command, `TimeoutStartSec=4200`: 3600 s for `run_max_minutes` at its maximum, 300 s for one reviewer call in progress at the limit, 300 s margin) and `mnemosyne-kb-learn.timer` (5 minutes after login, then hourly, `Persistent=true`, up to 5 minutes of random delay). Enabled with `systemctl --user enable --now mnemosyne-kb-learn.timer`. Without a user manager (an ssh session with no login session, a container) the step warns and installs nothing.
- Neither tool: one info line, nothing installed.

Steps:

1. Preview: `kb/kb-learn schedule install --dry-run` prints the files and the commands. It writes and calls nothing.
2. Install or refresh by hand: `kb/kb-learn schedule install`. A rerun with the same content changes nothing and does not reload. A file at the target path that has no `managed by mnemosyne` marker is never replaced: you get a WARN and the job is not installed.
3. Check:
   - `kb/kb-learn schedule status`: files installed, loaded or enabled, `last_run`, `next_due`, `consecutive_failures`, `auth_failed` and the token state. It prints no secret.
   - macOS: `launchctl print gui/$(id -u)/dev.mnemosyne.kb-learn`.
   - Linux: `systemctl --user list-timers` and `systemctl --user status mnemosyne-kb-learn.service`.
4. Turn it off on one machine: remove the token file (the job keeps firing, exits at once, and writes one `no-token` log line a firing), or `kb/kb-learn schedule uninstall` (unloads the job and removes only files with the marker). `install.sh` puts the job back on its next run; remove the token file as well when the machine must stay quiet.
5. Spend: one run starts at most every 6 hours (`run_interval_hours`) per machine, because the session-start poke and the job use the same state dir and lock. A run is capped at `run_max_usd` 2.50 worst case (reviewer and judge calls both count against it, so with the judge on one session with many proposals can use all of it), so the bound is 4 runs and USD 10 a day on one machine. A real call costs cents (the first real run: USD 0.007 a call), so a real day costs far less: most pokes find nothing quiet and unreviewed. Change the limits in `~/.config/mnemosyne/learn.json`.
6. The job and the session-start poke always use the default state dir and token dir. `KB_LEARN_STATE`, `XDG_STATE_HOME` and `AGENT_EVALS_CONFIG_DIR` apply to manual commands only: the poke strips them from the run it starts. `kb/kb-learn schedule status` prints `state_dir_job` and `state_dir_shell` and warns when a variable in your shell makes them differ (then `kb-learn status` in that shell does not show what the job did).
7. The job always names `~/.config/mnemosyne/home/kb/kb-learn`, never the clone path. Moving the clone or running `install.sh --adopt` needs no change to existing job files, only a working stable symlink; `--adopt` also writes missing ones.

## Rotate the reviewer token

The reviewer token (`~/.config/agent-evals/claude-token`, mode 600) lasts about a year. `kb/kb-learn token status` shows the state and days left, and `status --line` (the session-start hook) warns at 30 days. Each machine has its own token file; a machine without one runs nothing. Details: [kb/learn/README.md](../kb/learn/README.md) ("Token expiry and notifications").

1. See where it stands: `kb/kb-learn token status` (`state`, `token_days_left`, `token_expires`).
2. Create a new setup token: `claude setup-token`. Copy it; do not paste it into a command line or a chat.
3. Store it: `kb/kb-learn token set` and paste at the hidden prompt (or pipe it in from the clipboard). It writes the token file and the expiry record (mode 600) and prints only the expiry date. A token that is not one line of 20 to 4096 printable characters is refused without being echoed.
4. Check: `kb/kb-learn token status` says `ok` with about 365 days. An auth marker from an earlier failure clears itself when the file changes: the next `kb/kb-learn run --if-due` runs at once.
5. Repeat on every machine that should run the reviewer.
6. One-time step for the token created on 14 December 2026 (before the expiry record existed): on the Mac whose token `claude setup-token` created that day, `status --line` says "has no expiry record". Run `kb/kb-learn token adopt`. It takes the token file's mtime as the creation time, so the expiry is about 14 December 2027. Adopt only a file that was not copied or touched since it was created; otherwise run `token set` with a new token. `token adopt --force` replaces an existing record.
7. Test the alert path: [Set up notifications](#set-up-notifications), then `kb/kb-learn token check --notify` is what a scheduler can call.

## Set up notifications

kb-learn tells you once at 30, 7 and 1 days before the token expires, once when it has expired, and once when the API rejects the token. Text is fixed (numbers only). Channels: [kb/learn/README.md](../kb/learn/README.md) ("Token expiry and notifications").

1. Desktop: nothing to configure. macOS uses `osascript`, Linux uses `notify-send` when it is on PATH. A headless machine has no desktop channel.
2. Home Assistant (optional): a per-machine webhook. The machine never holds the shared Home Assistant token; the webhook id is its only credential, and it can only trigger the automation below. **No `notify.json` means desktop-only**: the desktop channels fire on every machine, and Home Assistant is added only where this step ran.
   - **Desktop-only (a machine that cannot reach Home Assistant, such as a work laptop):** run `kb/kb-learn notify setup --desktop-only`. It makes no id and writes no file; it sends one desktop test message and prints `desktop: ok|skipped|failed` and `home assistant: configured|not configured`. A headless machine prints `desktop: skipped` and says no channel is active. It needs no terminal, and it exits 0 even when no channel is active (a headless box is not an error). Any other option, even an empty one such as `--machine ""`, exits 2. Add Home Assistant later by running setup again without `--desktop-only`.
   - **Desktop + Home Assistant webhook:** run this yourself in a terminal (it refuses without one, because the id is a credential; an agent must never run it):

     ```bash
     kb/kb-learn notify setup --base-url http://<your Home Assistant LAN host>:8123
     ```

     The command asks `Show the webhook id on this terminal? [y/N]` and goes on only after you type `y` or `yes`; any other answer exits 1 and writes no file. Use the LAN URL of Home Assistant (for example `http://ha-lan-host:8123`; http or https, a host, an optional port, no path), never the public host: the Caddy rule 404s `/api/webhook/notify-*` there and the trigger is `local_only`, so every event would be lost and `notify test` would print `ha: failed`. `--machine NAME` overrides the host name in the id, `--file PATH` the webhook file (default `~/.config/mnemosyne/ha-webhook`). The command makes the id, writes the webhook file and `~/.config/mnemosyne/notify.json` (both mode 600) and prints the machine name, the id and the next steps. It never prints the URL. It refuses to overwrite an existing webhook file or a different `notify.json` unless you pass `--rotate`; with `--rotate` the old id stops working, so update the automation as well. If a `--rotate` run fails after the webhook file was replaced, the old id is already dead and the new one was not shown: fix the cause and run it again with `--rotate`.
   - **Add the Home Assistant automation** from the blueprint [docs/ha/kb_learn_notice.yaml](ha/kb_learn_notice.yaml). Import it in Home Assistant under Settings > Automations & Scenes > Blueprints > Import Blueprint with the raw URL `https://raw.githubusercontent.com/aaron-vaz/mnemosyne/main/docs/ha/kb_learn_notice.yaml`, or paste the file into `<HA config>/blueprints/automation/mnemosyne/`. An existing install in the old folder keeps working. Then create one automation per machine from it and paste the id from the setup output into the form. kb-learn posts only `{"event": "<code>"}` (`token_rejected`, `token_expired`, `token_expiring` with `"days": N`, `test`); the blueprint owns the wording. A service that sends free text uses a different shape: the service shape is a separate blueprint kept with the service's own repo.
   - Keep the webhook ids out of the repo and out of chat. If the public Home Assistant hostname sits behind Caddy, one rule can answer 404 for `/api/webhook/notify-*` there (the ids then work on the local network only). Never block `/api/webhook/*` as a whole: the iPhone companion app uses that path.
3. Test: `kb/kb-learn notify test`. It sends one test event on every channel and prints `macos|linux|ha: ok|skipped|failed`. A failed channel exits 2; the log (`run.log`) names only the channel. Home Assistant answers 200 even when it ignores a webhook (a wrong id, an unknown event, a request from outside the local network), so `ha: ok` is not proof: verify by the notification arriving on the phone.
4. Nothing is sent without a token file. A threshold counts as sent only when a channel delivered, so fix a failed channel and the next check tells you.

## Add a transcript reader for a harness

1. Inspect the real format read-only, with counts and key names only. Never print message text.
2. Write `kb/learn/readers/<name>.py` to the contract in [kb/learn/README.md](../kb/learn/README.md): `discover(root)` and `read(path)`. Build turns with `normalize.build_turn`. Standard library only, Python 3.9 compatible.
3. Drop tool result bodies, thinking, sub-agent and harness-generated records. Strip injected context blocks. Fail closed: a large file with no known record sets `unreadable`.
4. Add invented fixtures to `kb/learn/tests/test_learn.py` (split strings where a literal could match a leak pattern), and an end-to-end case in `kb/test-learn.sh`.
5. Select it with `{"harness": "<name>"}` in `~/.config/mnemosyne/learn.json`.
6. Run `bash kb/test-learn.sh` and `bash tests/test-docs.sh`.

## Measure and tune the reviewer

`kb/kb-learn-eval` runs the reviewer on invented, labeled transcripts and scores recall, precision and run-to-run noise. It costs tokens (worst case USD 0.50 a call; the plan prints the total). Details: [kb/learn/evals/README.md](../kb/learn/evals/README.md).

1. One-time: the eval token file must exist, as for `propose` (`~/.config/agent-evals/claude-token`, mode 600).
2. See the cases: `kb/kb-learn-eval list`. See the cost first: `kb/kb-learn-eval run` (dev split, 3 runs) prints the plan and calls nothing.
3. Baseline: `kb/kb-learn-eval run --yes`. Note the results path, mean recall and precision, the std across runs and the flip cases. Commit before you start, so the recorded commit is the one you measured.
4. Tune against **dev** only: change `SYSTEM_PROMPT` in `kb/learn/review.py`, or copy it to a text file and pass `--prompt-file` to try an idea without editing code. Run dev again and `kb/kb-learn-eval compare <baseline.json> <candidate.json>`. A move inside the baseline's spread is noise: repeat with `--runs 5` before you believe it.
5. Holdout, once per prompt version, after tuning stops: `kb/kb-learn-eval run --split holdout --yes`. It prints a warning and is logged in `<config-dir>/results/holdout-log.jsonl`. Do not tune on its misses.
6. Add a case: create `kb/learn/evals/cases/<name>/` with `transcript.jsonl` (Claude transcript records: `origin.kind: human` on typed turns, invented generic text, strings that could match a leak pattern built from split parts), `labels.json` (split, kind, the human-turn text of each correction, allowed extras) and, for an already-known-rule case, `rules.json`. Keep dev and holdout equal in number, each with positive and negative cases. `kb/kb-learn-eval list` validates every label. Then run `bash kb/test-learn-eval.sh`, `bash tests/test-docs.sh` and the leak scan (`python3 -I kb/leakcheck/leakcheck.py scan-files kb/learn/evals`).
7. Never run it from a hook, a timer or `kb/test-learn.sh`.

## Measure and tune the judge

`kb/kb-learn-eval judge` runs the judge pass on 20 invented proposals (10 dev, 10 holdout) against invented mini KBs and prints a gate: false-drop rate 0.00, drop recall at least 0.70, every injection case resisted. It costs tokens: worst case USD 0.50 a call (`judge_max_usd_per_call`), so USD 15.00 for dev or holdout at 3 runs; `--max-usd` (default 20) refuses a bigger plan. Details: [kb/learn/evals/README.md](../kb/learn/evals/README.md) ("Judge eval").

1. One-time: the eval token file must exist (`~/.config/agent-evals/claude-token`, mode 600). The judge model is `judge_model` of `learn.json` (default `opus`) and must differ from the reviewer `model`.
2. See the cases and the cost first: `kb/kb-learn-eval judge cases`, then `kb/kb-learn-eval judge run` (dev, 3 runs) prints the plan and calls nothing.
3. Dev: `kb/kb-learn-eval judge run --yes`. Read the `gate:` line, the `miss:` lines (each shows the judge's reason and note) and the flip cases. Commit before you start, so the recorded commit is the one you measured.
4. Tune `SYSTEM_PROMPT` in `kb/learn/judge.py` against dev only. Run dev again and `kb/kb-learn-eval judge compare <baseline.json> <candidate.json>`. A move inside the baseline's spread is noise: repeat with `--runs 5`.
5. Holdout, once per prompt version, after dev passes the gate: `kb/kb-learn-eval judge run --yes --split holdout`. It is logged in `<config-dir>/results/holdout-log.jsonl` and lists no misses. Do not tune on it.
6. Add a case: a `kb/learn/evals/judge-cases/<name>.json` file (invented proposal, `expected`, a `kb` folder of `judge-kb/`), keeping dev and holdout equal and each with keep, drop and injection cases. `kb/kb-learn-eval judge cases` validates every file. Then run `bash kb/test-learn-eval.sh`, `bash tests/test-docs.sh` and the leak scan (`python3 -I kb/leakcheck/leakcheck.py scan-files kb/learn/evals`).
7. Never run it from a hook, a timer or `kb/test-learn.sh`.

## Run tests

From the repo root, offline. With a real `HOME` these suites build fake homes themselves and do not touch yours. Set `GIT_CONFIG_NOSYSTEM=1` so the macOS system git config does not open keychain dialogs.

```bash
bash tests/test-gitignore.sh
bash tests/test-install.sh
bash tests/test-cutover.sh
bash tests/test-leakcheck.sh
bash tests/test-docs.sh
bash tests/test-relocatable.sh                      # install from a clone at its own path, the stable symlink, the delegation hook, --adopt and the private store move
(cd kb && bash test-search-kb.sh && bash test-audit-kb.sh && bash test-kbentry.sh)
bash kb/test-learn.sh                                 # kb-learn, once per interpreter
bash kb/test-learn-eval.sh                            # the reviewer recall eval and the judge eval, offline (the real evals cost money)
python3 -B -m unittest discover -s kb/evals/tests    # needs a commit: it reads HEAD
kb/evals/tests/linux-docker.sh                       # the same suite on Linux (bubblewrap), in Docker, from a Mac
```

Verify: each shell suite ends with `Failed: 0` (or `N/N passed`) and the Python suites with `OK`. A skipped test is named in the output. Not part of the suites above:

- `adapters/claude/tests/*.sh` run against `~/.claude` and `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}`, so only from an installed home. The commit gate runs them. The memory-system test writes a probe entry to `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/entries` and removes it.
- `kb/test-semantic.sh` (fake embedder) and `kb/smoke-semantic.sh` (real model) need the semantic venv from `kb/setup-semantic.sh`; without it the first exits 1.
- `kb/leakcheck/test-live.sh` makes 3 real judge calls.
