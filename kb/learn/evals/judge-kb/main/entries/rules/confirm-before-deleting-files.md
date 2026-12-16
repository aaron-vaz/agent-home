---
name: "confirm before deleting files"
description: "Ask the person before deleting any file or directory that the task did not create"
type: feedback
tags: [safety, files]
status: active
---

Ask first before you delete a file or directory that the current task did not create.

**Why:** A deletion cannot be undone without a backup, and the person knows what is still needed.

**How to apply:** About to run rm or a delete call on a path the task did not create: stop and ask.
