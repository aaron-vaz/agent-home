---
name: mnemosyne-must-work-from-any-directory
description: Mnemosyne, the second brain, must work from any repo or directory. The user does not want to start sessions inside its clone.
type: feedback
tags: [mnemosyne, second-brain, kb, hooks, claude-config]
status: active
---

The user starts agent sessions in the repo they work in, not in the mnemosyne clone. This is where their design differs from the agent-home paper.

**Why:** The user said on 2026-12-12 that they do not want to keep starting sessions in the mnemosyne clone.

**How to apply:**
- Load rules, skills and hooks from each agent's global config, never from a file found through the working directory.
- Use absolute paths under `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}`, the mnemosyne clone. It lives next to the dotfiles repo, never in a fixed home directory. Sync commands use `git -C ${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}`.
- Do not require project checkouts inside the clone.
