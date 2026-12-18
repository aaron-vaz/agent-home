# OpenCode Global Instructions

Read `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/global/AGENTS.md` and `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/global/persona.md` first. They are the source of truth for every agent. This file adds only what is specific to OpenCode. If the two disagree, the global files win.

## QUICK START

```bash
# Search the KB (shared with every harness)
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh --tag <tag> --brief
${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh <keyword> --brief

# Build/test commands
./gradlew build test spotlessCheck    # Gradle
npm run lint test build               # npm
```

## REFERENCES

`install.sh` does not link `agents.d/` into `~/.config/opencode`. Read these files from the repo clone.

| Topic | File |
|-------|------|
| Agent & Model Config | `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/adapters/opencode/agents.d/AGENTS.agents.md` |
| Custom Skills | `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/adapters/opencode/agents.d/AGENTS.skills.md` |
| Workflows (Build/Test/Git/Debug) | `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/adapters/opencode/agents.d/AGENTS.workflows.md` |
| Conventions & Anti-Patterns | `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/adapters/opencode/agents.d/AGENTS.conventions.md` |
| Configuration Setup | `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/adapters/opencode/agents.d/AGENTS.config.md` |
| Learnings & Corrections | `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/adapters/opencode/agents.d/AGENTS.learnings.md` |

## KEY CONVENTIONS

| Rule | Details |
|------|---------|
| Test style | Spock-style: `// Given`, `// When`, `// Then`, `// And` on single lines; explanation comments above the block |
| `runTest` usage | Only when testing suspend functions, never for `.block()` on Reactor Mono or blocking I/O |
| No `StepVerifier` | Use `awaitSingle()` / `awaitFirstOrNull()` for coroutine tests; avoid Reactor testing utilities |
| No JVM assert | Never `assert()` in tests: use `assertTrue`, `assertEquals`, `assertFailsWith` etc. |
| No try-catch in tests | Use `assertFailsWith` etc. |
| No type suppression | Never `as any`, `@ts-ignore`, empty catch |
| Fix root causes | Not symptoms; after 3 failures: STOP, REVERT, ask the user |
| Check file changes | Before writing, re-read if the file may have changed since the last read |

## WHERE TO LOOK

| Task | Check |
|------|-------|
| Build config | `build.gradle.kts`, `settings.gradle.kts` |
| Dependencies | `gradle/libs.versions.toml` |
| Project structure | Project `AGENTS.md` or `CLAUDE.md` |
| Code patterns | Existing similar files in the same module |
| Knowledge base | `${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/kb/search-kb.sh` |

## MODE SWITCHING

**OpenCode requires MANUAL mode switching (type `/mode <name>` in chat)**

| Mode | Best For | Model | Tools |
|------|----------|-------|-------|
| `build` | Coding, editing, testing (default) | kimi-k2.5 | All tools |
| `plan` | Architecture, design, analysis | qwen3.7-max | Read-only |
| `review` | Code review, analysis | kimi-k2.6 | Read-only |

### When to Switch Modes

**PLAN mode — start here when:**
- Designing new features or systems
- Architecture decisions
- Refactoring large components
- Adding major functionality
- Complex requirements breakdown
- Exploring unfamiliar code domains
- Investigating multi-file bugs before fixing

**BUILD mode (default) — stay here for:**
- Bug fixes (after root cause identified)
- Small enhancements (1-2 files)
- Writing tests
- Documentation
- Code cleanup
- 90% of day-to-day work

**REVIEW mode — switch before committing:**
- Self-review before PR
- After significant changes (>5 files)
- Analyzing code issues or regressions

### Signal Phrases

When you hear these, suggest the corresponding mode:

| Signal | Mode | Why |
|--------|------|-----|
| "add feature", "build X", "new endpoint/service", "create module" | `plan` | New code paths need design first |
| "refactor", "reorganize", "migrate", "replace" | `plan` | Structural changes need exploration |
| "why does X break", "investigate", "figure out" | `plan` | Understand before fixing |
| "fix this bug" (root cause known) | `build` | Clear path to solution |
| "update tests", "add test for" | `build` | Implementation task |
| "looks good", "review this", "check my work" | `review` | Analysis only |

### Mode Lifecycle

For non-trivial work, follow this flow:

```
plan → build → review
  ↓       ↓       ↓
Design   Implement  Verify
```

- **Start in plan** for anything touching >3 files or introducing new concepts
- **Move to build** once the approach is agreed upon
- **Switch to review** before committing significant changes
- **Stay in build** for small, well-scoped changes

### How to Switch

```bash
/mode plan     # For architecture/design
/mode build    # For coding (default)
/mode review   # For code review
```

Or start with a mode:
```bash
opencode --mode plan
```

