# AGENTS.md (agent-home)

For agents working IN this repo. The global instructions that every session loads are `global/AGENTS.md`, not this file.

## Routing

| I want to... | Read / run |
|--------------|------------|
| Set up a new machine | Runbook "Install" |
| Move a machine from the dotfiles layout | Runbook "Cutover" |
| Add a skill | Runbook "Add a skill" |
| Add a KB entry | `kb/AGENTS.md` (filing), `kb/README.md` (format, search) |
| Change global instructions | Runbook "Edit global instructions" |
| Change Claude Code config or hooks | `adapters/claude/README.md` |
| Change OpenCode config | `adapters/opencode/README.md`, `adapters/opencode/INSTALL.md` |
| Guard a public repo against leaks | Runbook "Add a public repo to the guard"; details `kb/leakcheck/README.md` |
| Add a leak-check harness adapter | Runbook "Add a harness adapter" |
| Run tests | Runbook "Run tests" |
| Run the evals (real harnesses on macOS with sandbox-exec and Linux with bubblewrap) | `kb/evals/README.md` |

## Conventions

- Bash: `set -euo pipefail`, `[[ ]]`. BSD and GNU tools both work (macOS and Linux).
- KB scripts in Python use the standard library only. The optional semantic search extra is pinned in `kb/requirements-semantic.txt` (set up with `kb/setup-semantic.sh`).
- Comments only for what the code cannot say.
- Public repo: no employer, internal host, personal email or private product name anywhere.
- Never commit `kb/private`, index files, `kb/usage.log` or `*.local.json` (all in `.gitignore`).

## Runbooks

### Install

```bash
git clone <origin> ~/.agents
mkdir -p ~/.config/agent-home && echo '<private-store-git-url>' > ~/.config/agent-home/private-url   # optional
~/.agents/install.sh --dry-run
~/.agents/install.sh
```

- The repo must live at `~/.agents`: hooks expect the KB at `~/.agents/kb`. The installer warns otherwise.
- `private-url` holds the private KB store git URL; the installer clones it to `kb/private`. Without it, the installer warns and skips.
- For each harness that is present, the installer links: Claude Code (`~/.claude`): `CLAUDE.md`, `settings.json`, `mcp.json`, `README.md`, `persona.md`, `agents`, `hooks`, `rules`, `references`, `scripts`, `startup`, `tests`, `workflows`, `skills` and `kb`, plus `~/.mcp.json`. OpenCode (`~/.config/opencode`): `AGENTS.md`, `settings.json`, `opencode.json`, `oh-my-opencode.json`, `skills`, `kb`, `snippet`, `learnings`.
- It is idempotent. It never overwrites or deletes a foreign file or link: a conflict is skipped with a warning.
- There is no `~/.claude/AGENTS.md` link on purpose. Claude Code also loads `.claude/AGENTS.md` from every ancestor directory including `~`, and `CLAUDE.md` already imports the global file, so the link made it load twice.

### Cutover

For a machine on the old layout (`~/.agents` a plain directory, configs linked into the dotfiles repo):

```bash
./cutover.sh --dry-run
./cutover.sh
./rollback.sh <meta-dir>      # undo; --dry-run first
```

- Options: `--source <git url or path>`, `--old-root <dir>`, `--skip-claude-check`.
- Nothing is deleted. The old `~/.agents` moves to `~/.agents.pre-move-<ts>`, per-machine state is copied into the clone, and the retargeted links are recorded in `~/.agents-cutover-<ts>/` (the meta dir).
- On a verify failure the script prints the rollback command and exits non-zero. It does not roll back by itself.
- `rollback.sh` moves the new `~/.agents` to `~/.agents.failed-<ts>` and restores the backup. It refuses if the backup is gone.

### Add a skill

1. Create `skills/<name>/SKILL.md` (follow a neighbouring skill) and track it.
2. Installer-managed skills (`aws-*`, `amazon-bedrock`, `launch-with-aws`, `signing-in-to-aws`, `synced/`, `.trash/`) share `skills/` but are ignored by name in `.gitignore`. Add any new installer-written skill name there, then run `bash tests/test-gitignore.sh`.
3. OpenCode-only skills go in `adapters/opencode/extra-skills/`.

### Add a KB entry

Follow `kb/AGENTS.md` (which folder) and `kb/README.md` (entry format, `kbentry.py`). Store rule: public `kb/entries/` only if the entry names no employer, private product, internal host or person; otherwise `kb/private/`.

### Run tests

From the repo root:

```bash
bash tests/test-gitignore.sh
bash tests/test-install.sh
bash tests/test-cutover.sh
bash tests/test-leakcheck.sh
(cd kb && bash test-search-kb.sh && bash test-audit-kb.sh && bash test-kbentry.sh && bash test-semantic.sh)
python3 -B -m unittest discover -s kb/evals/tests    # needs a commit: it reads HEAD
kb/evals/tests/linux-docker.sh                       # the same suite on Linux (bubblewrap), in Docker, from a Mac
```

`adapters/claude/tests/*.sh` run through the commit-gate hook against `~/.claude`, so only from an installed home. The memory-system test writes a probe entry to `~/.agents/kb/entries` and removes it.

### Add a public repo to the guard

1. Append the absolute repo path to `~/.config/agent-home/public-repos`.
2. Run `kb/leakcheck/leakcheck-install install --dry-run`, then `kb/leakcheck/leakcheck-install install`. Add `--chain` if the repo already has a `pre-push` hook.
3. Run `kb/leakcheck/leakcheck-install status`. It must say `installed` for the repo.

- Employer, product and host names go in `~/.agents/kb/private/leak-patterns.txt`, never in this repo.
- If a push is blocked, fix the content. Do not work around the hook.

### Add a harness adapter

1. Create an executable `kb/leakcheck/adapters/<harness>.sh` (name matches `^[a-z0-9][a-z0-9-]*$`). Copy `claude.sh`.
2. Contract: prompt on stdin, raw model text on stdout, `LEAKCHECK_MODEL` in the env, cwd is an empty temp dir. Exit 0 on success, 127 when the binary is missing, anything else is an error. No tools for the model.
3. Test it: `python3 -I kb/leakcheck/leakcheck.py judge --harness <harness>` with sample material on stdin. Add the offline cases to `tests/test-leakcheck.sh`.

### Run evals

See `kb/evals/README.md`.

### Edit global instructions

- `global/AGENTS.md` and `global/persona.md` are the always-loaded text.
- `global/` stays harness-neutral. Claude-only text (the delegation rules) lives in `adapters/claude/CLAUDE.md`, which also imports them with relative `@../../global/AGENTS.md` and `@../../global/persona.md`. Keep the imports relative: they resolve against the symlink target.
- OpenCode: it does not import `global/`. `~/.config/opencode/AGENTS.md` links to `adapters/opencode/AGENTS.md`, a separate file. Edit it too when a rule applies to both harnesses.
