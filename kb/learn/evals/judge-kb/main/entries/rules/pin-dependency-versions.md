---
name: "pin dependency versions"
description: "Pin every dependency to an exact version in the manifest, no ranges"
type: feedback
tags: [dependencies]
status: active
---

Write exact versions in the dependency manifest. Never use ranges or latest.

**Why:** A range lets a build change without a commit, which makes failures hard to reproduce.

**How to apply:** Adding or editing a dependency line: write the exact version.
