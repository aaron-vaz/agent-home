# agent-home

The home for AI coding agent configuration: harness-neutral instructions, a knowledge base (KB), skills and adapters for Claude Code and OpenCode. Clone it to `~/.agents` by default; any path works (see [Another path](#another-path)).

## Layout

| Path | What |
|------|------|
| `global/` | Always-loaded instructions: `AGENTS.md`, `persona.md` |
| `kb/` | KB scripts, hooks helpers, `entries/` (public store), `evals/` |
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
git clone <origin> "${AGENT_HOME:-$HOME/.agents}"    # another path works, see below
# optional: the git URL of the private KB store
mkdir -p ~/.config/agent-home && echo '<private-store-git-url>' > ~/.config/agent-home/private-url
${AGENT_HOME:-$HOME/.agents}/install.sh --dry-run
${AGENT_HOME:-$HOME/.agents}/install.sh
```

## Another path

Every script finds the repo from its own location, so the clone can live anywhere (for example next to the dotfiles repo on a machine whose `~/.agents`, the location used by default, holds other files). `install.sh` writes the clone's absolute path to `~/.config/agent-home/root`; the SessionStart hook prints it as `agent-home root:` and exports `AGENT_HOME` for the session. Steps: [docs/runbooks.md#install-agent-home-at-another-path](docs/runbooks.md#install-agent-home-at-another-path).

This repo is public. Anything private (employer, internal hosts, personal data) belongs in the private KB store, which is a separate clone.

Public repos can be guarded by a git `pre-push` hook that blocks tokens, private hosts, personal paths and e-mails before a push. It is installed per machine from a list of repos. See [kb/leakcheck/README.md](kb/leakcheck/README.md).

Working in this repo as an agent or contributor: read [AGENTS.md](AGENTS.md).
