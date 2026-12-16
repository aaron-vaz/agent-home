---
name: "run formatter before commit"
description: "Run the repo formatter before every commit so diffs hold no style noise"
type: feedback
tags: [formatting, commits]
status: active
---

Run the formatter that the repo configures before you commit, and stage what it changes.

**Why:** The reviewer should see logic changes, not whitespace churn.

**How to apply:** About to commit code in a repo that has a formatter config: run it first.
