---
name: wait-for-background-agents-do-not-poll-files
description: After starting a background agent, wait for its completion notification. Do not poll for its report file in a sleep loop: each failed read shows as an error to the user. Check progress with git status or the handoff note, at most a few times.
type: feedback
tags: [process, delegation, background-agents, polling, status-reporting]
status: active
---

A loop that reads a file that does not exist yet fills the user's screen with errors.

**Why:** The agent waited for a worker's report with a loop that tried to read the report file about every 25 seconds. Every miss printed "File does not exist". The user asked why it kept trying to read that one file. The completion notification arrives by itself, and workers often cannot write report files at all (the report is their final message).

**How to apply:** After you start a background agent, end the turn or do other work, and let the completion notification arrive. Never loop on a file read. If you need progress, run one command (git status, the handoff note, a test run) and say what you saw. Tell workers that their final message is the report, so no report path is needed.

## Related

- [[dont-announce-work-that-has-not-been-launched]]
- [[delegated-agents-turn-budget-and-handoff]]
