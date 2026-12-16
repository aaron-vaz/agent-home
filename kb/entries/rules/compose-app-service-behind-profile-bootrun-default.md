---
name: compose-app-service-behind-profile-bootrun-default
description: "When adding the app itself to a dev docker compose stack where developers normally use bootRun, put the app service on a compose profile."
type: feedback
tags: [kb-learn]
status: active
---

**Why:** The user said the app service should only be on a profile, because in normal cases dev uses bootRun rather than the containerized app.

**How to apply:** Add profiles: ["app"] (or similar) to the application service in dev compose files, so a plain docker compose up starts only the dev dependencies. Start the app container explicitly with --profile app when it is needed.
