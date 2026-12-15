# Code Style (All Languages)

## Guard clauses
Early returns keep the happy path left-aligned: edge cases first, main logic unindented.

```
// Bad - nested happy path
if (user != null) {
    if (user.isActive) {
        doWork(user)
    }
}

// Good - guard clauses
if (user == null) return
if (!user.isActive) return

doWork(user)
```

## PR description style

- **`## Summary`**: bullet list for simple PRs; named `##` sections (e.g. `## Primary`, `## Toolchain`) for complex ones.
- **`## Context`**: when the motivation is not obvious from the summary.
- **Inline comments on change bullets**: parenthetical rationale, constraints, caveats:
  `- **Spotless**: 7.2.1 → 8.2.1 (8.2.1 required — 8.0.0 breaks with Spring Boot 4 transitive deps)`
- **Test plan**: only when manual verification is needed after merge (unchecked boxes). Omit it when automated tests cover the change. Never a checked-box list (`- [x]`).
- **Self-annotate after creation:** post inline comments on diff lines for non-obvious choices, constraints and areas that need careful review. Batch them with `gh api repos/{owner}/{repo}/pulls/{number}/reviews` and a `comments` array (`path`, `line`, `body`). This is separate from the description.

## General principles
- Prefer immutability (`val` over `var`, immutable collections).
- Explicit over implicit.
- Fail fast with clear error messages.
- Small, focused functions.
- Clear names, no abbreviations.
