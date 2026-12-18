# OpenCode Configuration

OpenCode config for mnemosyne: instructions, settings, skills, snippets and a learnings file. `install.sh` links it into `~/.config/opencode/`.

## Layout

```
adapters/opencode/
├── AGENTS.md          # OpenCode-specific instructions (read global/AGENTS.md first)
├── agents.d/          # Reference modules (not linked; read from the clone)
├── settings.json      # OpenCode settings
├── opencode.json      # Provider config, modes, plugins, MCP
├── install.sh         # Link script
├── skills/            # Skills (linked)
├── extra-skills/      # Skills nobody links (manual use, see below)
├── snippet/           # Config snippet (linked)
└── learnings/         # Learnings file (linked)
```

## What install.sh links

`install.sh` runs from the repo-root `install.sh`. It links these into `~/.config/opencode/`:

- Files: `AGENTS.md`, `settings.json`, `opencode.json`. An existing plain file is moved aside as `<name>.pre-mnemosyne`.
- Directories: `skills`, `snippet`, `learnings`.

It skips a conflicting file or link with a warning. It does nothing when OpenCode is not set up (no `~/.config/opencode` and no `opencode` command).

`agents.d/` and `extra-skills/` are not linked.

## Instructions

OpenCode reads `~/.config/opencode/AGENTS.md`, which links to `adapters/opencode/AGENTS.md`. OpenCode has no documented import. That file therefore tells the agent to read `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/global/AGENTS.md` and `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/global/persona.md` first. Shared rules live only in `global/`. `AGENTS.md` here keeps the OpenCode differences: modes, Kotlin test style and the `agents.d/` references.

## Knowledge base

The KB is shared. Search it with the canonical script:

```bash
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh <keyword> --brief
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh --tag <tag> --brief
```

`kb/install.sh` also links the KB to `~/.opencode/kb` when that directory exists. Nothing in the OpenCode docs depends on that link.

## Skills

`skills/` is linked as one directory: `agents-md-validator`, `find-skills`, `jvm`, `kotlin-review`, `learnings`, `mermaid-diagram-creator`, `self-review`.

`extra-skills/` holds `jvm`, `kotlin-review`, `react-best-practices` and `self-review`. No installer links it. Three of the four names also exist in `skills/` with different content, so linking them would collide. To use one, copy or link it by hand, for example:

```bash
ln -s ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/adapters/opencode/extra-skills/react-best-practices ~/.config/opencode/skills/react-best-practices
```

`~/.config/opencode/skills` is itself a link to `skills/`, so that command writes into the repo. Commit or remove the new link afterwards.

## Learnings

`learnings/learnings.json` is a deprecated pointer. New knowledge goes in the KB. See `agents.d/AGENTS.learnings.md`.

## Making changes

Edit the files in the clone, not the links. Changes are live at once.

- Add a skill: create `skills/<name>/SKILL.md`. The directory link picks it up.
- Add a new linked file or directory: add its name to the loops in `install.sh`, to `tests/test-install.sh`, to `contract_links` in `cutover.sh` and to `contract_paths` in `rollback.sh`.

Run `bash tests/test-install.sh` after any change to `install.sh`. Run `bash tests/test-cutover.sh` after any change to `cutover.sh` or `rollback.sh`.

## Troubleshooting

| Issue | Solution |
|-------|----------|
| Link missing | Re-run `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/install.sh` and read its WARN lines |
| Config not loading | Check `ls -la ~/.config/opencode` |
| Skill not found | Check the directory exists in `skills/` |
| Changes not showing | Edit the clone, not a copy |

## See also

- [OpenCode documentation](https://opencode.ai/docs)
- `agents.d/AGENTS.config.md`: config reference
