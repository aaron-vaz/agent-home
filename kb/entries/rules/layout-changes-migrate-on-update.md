---
name: layout-changes-migrate-on-update
description: A change to mnemosyne that moves paths or renames identifiers ships an automatic, idempotent migration that runs on the normal update of an existing machine. No separate manual migration step.
type: feedback
tags: [mnemosyne, install, migration, update, claude-config]
status: active
---

A change to mnemosyne that moves a path, renames an identifier (env var, config or state dir, plugin id, job label) or changes the layout must migrate existing machines by itself when they update the usual way. A manual migration command can exist, but the update must not depend on it.

**Why:** The same install runs on several machines (Mac, Linux desktop, work laptop). The user said on 2026-12-17, during the planned rename of the system, that the migration must also run when an existing machine is updated. A manual step gets forgotten on one machine, and that machine then breaks.

**How to apply:**
- Put the migration in the path the update runbook and the dotfiles installer already run.
- Make it idempotent: safe on a fresh install, an old layout and an already migrated machine.
- Detect the old layout, keep backups (the `install.sh --adopt` precedent), never delete without the user, and print what moved.
- Test all three starting states.

## Related

- [[mnemosyne-must-work-from-any-directory]]
