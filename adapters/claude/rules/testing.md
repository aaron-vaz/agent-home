# Testing Rules

## Test structure

Tests follow Given-When-Then with `// Given`, `// When`, `// Then` labels (capitalised, no description after the label).

- Kotlin naming, `runTest`, `assertThrows`, Mockk and field rules: `rules/kotlin.md` (Testing section).
- No exceptions for simple tests: even one-liners need Given/When/Then.
- Comments go on their own line, never at the end of a code line.
- Never skip `// Given`. With no setup code, say why:
  ```kotlin
  // Given
  // setup in before each
  ```
- Never leave `// Then` empty: omit it only if there are no assertions.
- Use `assertEquals`, not `assert()`: better error messages.
- Never `assertTrue(x == y)`: use the specific assertion so a failure shows the actual values:
  - `assertTrue(a == b)` → `assertEquals(b, a)`
  - `assertTrue(!x)` → `assertFalse(x)`
  - `assertTrue(str.contains("..."))` → `assertContains(str, "...")`
  - `assertTrue(collection.contains(x))` → `assertContains(collection, x)`
  - `assertTrue(a === b)` → `assertSame(a, b)` from `org.junit.jupiter.api.Assertions`

## Test data

- JSON fixtures go in `src/test/resources/` or `integration-tests/.../tests/{TestClassName}/`: one fixture per file, meaningful names (`valid-request.json`, `edge-case-empty-list.json`), pretty-printed with 2-space indent.
- Match production enum constants exactly. Verify JSON ↔ model nullability and test both `null` and `{}` for optional fields. Kotlin specifics: `rules/kotlin.md`.

## Running tests

```bash
./gradlew test                                              # All tests
./gradlew :module:test                                      # Specific module
./gradlew :module:test --tests "TestClass"                  # Specific class
./gradlew :module:test --tests "TestClass.testMethod"       # Specific method
./gradlew :integration-tests:test                           # Integration tests
./gradlew clean test                                        # Clean + run
```

- The Elasticsearch Testcontainer is a shared singleton across all tests (see `ESContainer.kt`).
- Orphaned containers: `docker ps -aq --filter "label=org.testcontainers" | xargs docker rm -f`

## Before you mark tests passing

- All green: no failures, no skipped.
- The correct module/package shows in the output.
- No deprecated API warnings.

## Common CI pitfalls

1. **Gradle build cache false passes:** the cache key is unchanged after a dependency upgrade and Gradle skips the tests. Fix: `./gradlew clean test`.
2. **WireMock fixture staleness:** an upgraded library changes the serialization format and old fixtures break. Fix: run with `--info`, compare actual with the fixture, update. Use `ignoreExtraElements: true`.
3. **Spotless version constraints:** pin deliberately. A newer Spotless may be missing from the repo's artifact mirror, and an older one can break against the project's Spring Boot major. Check what the project already resolves before you bump.
