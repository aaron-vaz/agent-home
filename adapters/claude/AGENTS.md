# adapters/claude

Claude Code config: `settings.json`, `CLAUDE.md`, hooks, agent definitions, rules, references, startup prompts and tests. `install.sh` links them into `~/.claude`. Reference: [README.md](README.md).

## Entry points

- `settings.json`: permissions, env, model, status line. Linked, so an edit here changes the live config.
- `plugin/`: the hooks, as the `mnemosyne` plugin (`plugin/hooks/hooks.json`), so they load even where `settings.json` is not linked. It loads in place from the clone.
- `hooks/`: scripts that read the tool payload as JSON on stdin ([`references/hooks.md`](references/hooks.md), "Hook Input Contract").
- `agents/`, `rules/`, `references/`, `startup/`, `scripts/`, `workflows/`.
- `CLAUDE.md`: Claude-only text. It imports `global/` with relative paths.
- `install.sh` links an explicit list of files and directories, not a glob. `link-skills.sh` (Linux) links every skill in `skills/`.
- Steps for a hook: [runbook](../../docs/runbooks.md#add-or-change-a-claude-code-hook).

## Test

```bash
bash adapters/claude/tests/<name>-mechanical.sh   # one suite, from an installed home
bash tests/test-install.sh                        # the installer, in a fake home
```

## Traps

- The mechanical tests run against `~/.claude` and `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb`, not against a development clone.
- `hooks/run-claude-config-tests.sh` denies a `git commit` that stages files here when any `~/.claude/tests/*.sh` fails.
- There is no `~/.claude/AGENTS.md` link on purpose: Claude Code would load the global text twice. Keep the `CLAUDE.md` imports relative.
- This directory's `AGENTS.md` is not in the installer's list, so it is not linked. Keep it so.
