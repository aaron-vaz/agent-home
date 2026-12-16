---
name: 2026-12-16-omarchy-module-synced-workspaces
description: Why the dotfiles omarchy module exists and what it first held - synced workspaces across monitors (keys and bar clicks), confirmed working 2026-12-16. Steps to add a setting are the dotfiles runbook "Add an Omarchy setting", not here.
type: project
tags: [dotfiles, omarchy, hyprland, workspaces, monitors]
date: 2026-12-16
status: active
---

The user tracks Omarchy customizations in the dotfiles `omarchy` module (34e4aff, a2028ef). Layout and the add-a-setting steps live in the repo: `omarchy/AGENTS.md` and the runbook in `docs/agents/runbooks.md`.

First setting: `sync-workspaces.lua`. The user wants a workspace switch to change every monitor (Omarchy defaults to per-monitor 1-10). It covers SUPER+N, SUPER+SHIFT+N, TAB, the wheel and bar clicks; the user confirmed it works. Accepted gaps: clicks on guest workspaces stay per-monitor; follow_mouse can pull focus to the cursor's monitor.

## Corrections Made by User

- Agent dispatch tests switched the live screens without warning: say so before a test changes what is on the user's monitors.
- How-to content belongs in the repo's runbook, not the KB.
- The entry was first filed private for no content reason; the "Add a KB entry" runbook and the kb/AGENTS.md filing table already cover this.
