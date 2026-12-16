# Scans the files named on stdin (NUL-separated paths, relative to the repo root) for hard-coded
# default-clone paths. Prints "HIT path:line: text" per violation and a "scanned N files" summary last.
# Exits non-zero only when it crashes.
import os
import re
import sys

BAD = re.compile(
    r'\$HOME"?/\.agents'
    r'|\$\{HOME\}"?/\.agents'
    r"|~/\.agents(?![.\-\w])"
    r"|/\.agents/"
    r'|home\(\)\s*/\s*["\']\.agents'
    r'|["\']\.agents["\']'
)
SKIP_PREFIXES = ("kb/entries/", "kb/evals/cases/", "kb/learn/evals/cases/")
SKIP_FILES = {"cutover.sh", "rollback.sh", "tests/test-cutover.sh"}
# Markdown sections about the previous default location (the migration source): skipped, counted by section.
LEGACY_SECTIONS = (
    ("docs/runbooks.md", "## Move a machine from the dotfiles layout"),
    ("docs/runbooks.md", "## Move an existing ~/.agents install"),  # legacy ~/.agents
)
# A line that names the previous default location on purpose (migration code, its tests, its docs) carries this
# marker as a comment ("# legacy ~/.agents", or "<!-- legacy ~/.agents -->" in Markdown). The summary counts them.
LEGACY_MARKER = "legacy ~/.agents"  # legacy ~/.agents
# kb/evals marks the throwaway-home lines of its own test fixtures with this comment.
THROWAWAY_MARKER = "# eval throwaway home"
# kb/evals builds a throwaway home with its own copy of the repo at home/.agents.
THROWAWAY_PREFIX = "kb/evals/"
THROWAWAY = re.compile(r'home/\.agents/?|\$EVAL_HOME/\.agents/?|EVAL_HOME"\]\)\s*/\s*"\.agents"')


def in_throwaway(line, match):
    """True when the match sits inside the runner's throwaway-home path (home/.agents of a run)."""
    return any(span.start() <= match.start() and match.end() <= span.end() for span in THROWAWAY.finditer(line))


def main():
    paths = [p for p in sys.stdin.buffer.read().decode("utf-8").split("\0") if p]
    scanned = 0
    legacy_lines = 0
    legacy_sections = 0
    throwaway = 0
    for path in paths:
        if path.startswith(SKIP_PREFIXES) or path in SKIP_FILES:
            continue
        if not os.path.lexists(path):
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except UnicodeDecodeError:
            continue
        scanned += 1
        legacy = False
        for number, raw in enumerate(text.splitlines(), 1):
            if raw.startswith("## ") and any(path == name for name, _ in LEGACY_SECTIONS):
                legacy = any(path == name and raw.startswith(heading) for name, heading in LEGACY_SECTIONS)
            matches = list(BAD.finditer(raw))
            if not matches:
                continue
            if legacy:
                legacy_sections += 1
                continue
            if LEGACY_MARKER in raw:
                legacy_lines += 1
                continue
            line = raw
            if path.startswith(THROWAWAY_PREFIX) and (
                THROWAWAY_MARKER in raw or all(in_throwaway(line, m) for m in matches)
            ):
                throwaway += 1
                continue
            print("HIT %s:%d: %s" % (path, number, raw.strip()[:120]))
    print(
        "scanned %d files, allowed: %d legacy ~/.agents lines, %d lines in legacy sections, %d eval throwaway-home lines"  # legacy ~/.agents
        % (scanned, legacy_lines, legacy_sections, throwaway)
    )


main()
