---
name: "deploy staging with the release script"
description: "Deploy to staging with the release script in the repo, never by copying files by hand"
type: reference
tags: [deploys, staging]
status: active
---

Use the release script in the repo to deploy to staging. Do not copy files by hand.

**Why:** Hand copies skip the migration and smoke test steps that the script runs.

**How to apply:** Asked to deploy to staging: run the release script.
