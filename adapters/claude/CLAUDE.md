@../../global/AGENTS.md
@../../global/persona.md

# Claude Code

## Delegation (enforced)

The main session answers ad-hoc questions (reads, searches, explanations, small analysis) directly. Any task that edits code is delegated; "execute directly" means dispatch at once, not edit in the main thread.

- **Multi-unit work with disjoint file sets** (several modules, or edit + test + review stages) → `impl-orchestrator` (opus) with a full brief: goal, constraints, acceptance criteria, paths. It cannot edit; it splits work across `scout` (haiku, locate), `quick-editor` (sonnet, 1-3 mechanical files), `implementer` (sonnet, standard units), `test-runner` (haiku, verify) and `change-reviewer` (opus, independent review). Anything that edits stays sonnet or above.- **A single file or artifact** (one doc, script or bounded fix) → `implementer`, or `quick-editor` for 1-3 mechanical files, with the full brief. Do not resume the orchestrator change by change: each resume reloads its whole transcript. Batch the changes into one brief, or give a fresh worker the file on disk.
- **Briefs carry the turn budget.** Every delegated agent is cut off at its turn limit with no report. A brief states the limit, a handoff-note path, a report path, and whether git writes are allowed; size units to need under ~60% of the limit. Agents write the handoff note in their first 3 tool rounds, update it after each unit, stop new work at ~70%, and report (`PARTIAL` if unfinished) by ~85%. Resume an agent that stopped without a report once, with a pointer to its handoff note. Detail: `~/.claude/references/subagent-turn-budget-and-handoff.md`.
- **Never pass `model` when you spawn these custom agents**: it overrides the tier in the definition. Built-in agents (`Plan`, `Explore`, `general-purpose`) have no fixed tier: choose per task.
- `hooks/enforce-delegation.sh` denies main-thread Edit/Write/NotebookEdit outside `.claude/`, the mnemosyne clone (a valid `MNEMOSYNE_HOME`, or the clone the hook lives in) and temp dirs. For a deliberate direct edit, launch with `CC_MAIN_EDITS=1 cc`. Never dodge the hook through Bash (`sed -i`, heredocs, `python`/`tee` writes): delegate.
- Do not run the main session with `--agent` or the `agent` setting: it breaks the main-versus-subagent check (`agent_id` is present only in subagents).
- Nesting depth is 2: main → orchestrator → workers. Workers have no `Agent` tool.

After a significant `~/.claude` config change, update `~/.claude/README.md`.

# graphify
- **graphify** (`~/.claude/skills/graphify/SKILL.md`) - any input to knowledge graph. Trigger: `/graphify`
When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.
