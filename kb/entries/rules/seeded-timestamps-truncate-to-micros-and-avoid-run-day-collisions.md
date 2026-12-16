---
name: seeded-timestamps-truncate-to-micros-and-avoid-run-day-collisions
description: Integration tests that seed LocalDateTime.now() and assert equality after a Postgres round trip fail on Linux (nanosecond clock, microsecond column); tests that derive a weekday from now()+offset collide on some run days
type: feedback
tags: [testing, postgres, linux, macos, flaky-tests, integration-test]
status: active
---

Truncate a seeded timestamp to microseconds before it goes to Postgres, and never derive a fixture's weekday from the run date without checking it against fixed weekdays in the same test.

**Why:** The Linux JDK clock returns nanoseconds and the macOS JDK clock returns microseconds, while Postgres stores microseconds. A test that seeds `LocalDateTime.now()` and asserts equality after reading the row back passes on macOS and fails on Linux (`expected ...916529326 but was ...916529`). A fixture whose weekday is `now() + 36h` equals a fixed weekday on some days only, so the test fails on those run days on any OS.

**How to apply:** Seed with `LocalDateTime.now().truncatedTo(ChronoUnit.MICROS)` (one shared helper per module). When a fixture takes its weekday from the run date, pick the offset so the weekday avoids every fixed weekday the test asserts on. Run a full build on both OSes before you call a timestamp test green.

## Related

- [[verify-before-claiming-pass]]
