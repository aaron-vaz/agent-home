# mnemosyne

The home for AI coding agent configuration: harness-neutral instructions, a knowledge base (KB), skills and adapters for Claude Code and OpenCode. Clone it next to the dotfiles repo, `~/Code/shell/mnemosyne` by default; any path works (see [Where it lives](#where-it-lives)).

## Layout

| Path | What |
|------|------|
| `global/` | Always-loaded instructions: `AGENTS.md`, `persona.md` |
| `kb/` | KB scripts, hooks helpers, `entries/` (public store), `evals/` |
| `kb/mnemosyne` | Health report CLI (wrapper for `kb/health/`): `status`, `snapshot`, `selftest`, `report` |
| `kb/health/` | The health monitor package: cards, snapshot, CLI, HTML report, tests |
| `kb/private/` | Private KB store: a separate git clone, ignored here, never tracked |
| `skills/` | Repo-owned skills (`<name>/SKILL.md`) |
| `adapters/claude/` | Claude Code config: settings, hooks, agents, rules, references, tests |
| `adapters/opencode/` | OpenCode config and extra skills |
| `install.sh` | Links the harness configs and the KB to this repo |
| `cutover.sh`, `rollback.sh` | Move an old-layout machine onto this repo, and undo it |
| `docs/runbooks.md` | One runbook per repeatable task |
| `tests/` | Root test suites |

## Install

```bash
git clone <origin> ~/Code/shell/mnemosyne    # next to the dotfiles repo (its installer does this); another path works, see below
# optional: the git URL of the private KB store
mkdir -p ~/.config/mnemosyne && echo '<private-store-git-url>' > ~/.config/mnemosyne/private-url
~/Code/shell/mnemosyne/install.sh --dry-run
~/Code/shell/mnemosyne/install.sh
```

The install also registers the unattended reviewer job (a launchd agent on macOS, a systemd user timer on Linux). It does nothing on a machine without the reviewer token file; runbook [Schedule the reviewer](docs/runbooks.md#schedule-the-reviewer). Before its last line, the install lists the optional per-machine steps that are not done yet (runbook [Set up a new machine](docs/runbooks.md#set-up-a-new-machine)).

A machine that still has a clone at `~/.agents` runs `install.sh --adopt` from the new clone; it moves the private store too (runbook [Move an existing ~/.agents install to the new location](docs/runbooks.md#move-an-existing-agents-install-to-the-new-location)). <!-- legacy ~/.agents -->

## Where it lives

Every script finds the repo from its own location. The same install runs on every machine: a clone next to the dotfiles repo, never in `~/.agents`, which may hold anything else. `install.sh` keeps `~/.config/mnemosyne/home`, a symlink to the clone, as the stable path that the instruction files fall back to, and writes the clone's absolute path to `~/.config/mnemosyne/root`; the SessionStart hook prints it as `mnemosyne root:` and exports `MNEMOSYNE_HOME` for the session. Steps: [docs/runbooks.md#where-mnemosyne-lives-and-how-to-move-it](docs/runbooks.md#where-mnemosyne-lives-and-how-to-move-it). <!-- legacy ~/.agents -->

This repo is public. Anything private (employer, internal hosts, personal data) belongs in the private KB store, which is a separate clone.

Public repos can be guarded by a git `pre-push` hook that blocks tokens, private hosts, personal paths and e-mails before a push. It is installed per machine from a list of repos. See [kb/leakcheck/README.md](kb/leakcheck/README.md).

Working in this repo as an agent or contributor: read [AGENTS.md](AGENTS.md).
