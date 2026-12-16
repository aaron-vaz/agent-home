---
name: own-repo-build-config-no-lib-style-fallbacks
description: "When writing build config (Gradle etc.) in a repo the team controls, hardcode values and use native tool flags instead of custom properties with fallbacks."
type: feedback
tags: [kb-learn]
status: active
---

**Why:** The user objected to custom gradle properties with fallbacks in the Jib config, saying that the team controls the repo and this looks like library code. Native overrides such as Jib's -D flags already exist, and values like the image name can come from the root project name.

**How to apply:** In build files for an owned repo, do not add providers.gradleProperty(...).orElse(...) style knobs or helper vals for values nobody varies. Hardcode them, derive from existing project values (for example rootProject.name), and rely on the tool's own command-line overrides for rare cases.
