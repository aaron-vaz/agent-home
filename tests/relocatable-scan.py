# Scans the files named on stdin (NUL-separated paths, relative to the repo root) for hard-coded
# default-clone paths. Prints "HIT path:line: text" per violation, a "MARKERS path=count ..." line and a
# "scanned N files" summary last. Exits non-zero only when it crashes.
import os
import re
import sys

DOT = "."  # the scanner's own source names the old default only through this, so it needs no exemption
BAD = re.compile(
    r'\$HOME"?/\.agents'
    r'|\$\{HOME\}"?/\.agents'
    # a path component, the end of a sentence (a period, comma, semicolon or parenthesis after it) or a closing quote
    r"|~/\.agents(?![-\w]|\.\w)"
    r"|/\.agents(?![-\w]|\.\w)"
    r'|home\(\)\s*/\s*["\']\.agents'
    r'|["\']\.agents["\']'
)
SKIP_PREFIXES = ("kb/entries/", "kb/evals/cases/", "kb/learn/evals/cases/")
SKIP_FILES = {"cutover.sh", "rollback.sh", "tests/test-cutover.sh"}
# Markdown sections about the previous default location (the migration source): skipped, counted by section.
LEGACY_SECTIONS = (
    ("docs/runbooks.md", "## Move a machine from the dotfiles layout"),
    ("docs/runbooks.md", "## Move an existing ~/%sagents install to the new location" % DOT),
)
# A line that names the previous default location on purpose (migration code, its tests, its docs) carries this
# marker as a comment. Only these files may use it: anywhere else the line is a hit. The summary prints the count per
# file, and tests/test-relocatable.sh pins it, so a new marker line is a decision made in that test.
LEGACY_MARKER = "legacy ~/%sagents" % DOT
LEGACY_MARKER_FILES = (
    "install.sh",
    "tests/test-relocatable.sh",
    "tests/test-install.sh",
    "docs/runbooks.md",
    "README.md",
    "AGENTS.md",
)
# kb/evals builds a throwaway home with its own copy of the repo at home/<dot>agents. Only these exact spellings are
# exempt, each match on its own: a line is never exempt as a whole.
THROWAWAY_PREFIX = "kb/evals/"
THROWAWAY = re.compile(
    r'(?<![\w.-])home/\.agents/?'
    r'|\$EVAL_HOME/\.agents/?'
    r'|EVAL_HOME"\]\)\s*/\s*"\.agents"'
    r'|\bhome\s*/\s*"\.agents"'
    r'|"home"\s*/\s*"\.agents"'
    r'|\btmp\s*/\s*"\.agents"'
)
# The runner's own unit tests (kb/evals/tests/*.py) run scripts under HOME=<throwaway home>: there $HOME and ~ are that home.
THROWAWAY_MARKER = "# eval throwaway home"
THROWAWAY_HOME_PREFIX = "kb/evals/tests/"
THROWAWAY_HOME = re.compile(r'\$HOME/\.agents|~/\.agents')


def exempt_spans(path, raw):
    if not path.startswith(THROWAWAY_PREFIX):
        return []
    spans = list(THROWAWAY.finditer(raw))
    if path.startswith(THROWAWAY_HOME_PREFIX) and path.endswith(".py") and THROWAWAY_MARKER in raw:
        spans += list(THROWAWAY_HOME.finditer(raw))
    return spans


def covered(match, spans):
    return any(span.start() <= match.start() and match.end() <= span.end() for span in spans)


def main():
    paths = [p for p in sys.stdin.buffer.read().decode("utf-8").split("\0") if p]
    scanned = 0
    markers = {}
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
            if LEGACY_MARKER in raw and path in LEGACY_MARKER_FILES:
                markers[path] = markers.get(path, 0) + 1
                continue
            spans = exempt_spans(path, raw)
            if spans and all(covered(m, spans) for m in matches):
                throwaway += 1
                continue
            print("HIT %s:%d: %s" % (path, number, raw.strip()[:120]))
    print("MARKERS " + " ".join("%s=%d" % (name, markers[name]) for name in sorted(markers)))
    print(
        "scanned %d files, allowed: %d marker lines, %d lines in legacy sections, %d eval throwaway-home lines"
        % (scanned, sum(markers.values()), legacy_sections, throwaway)
    )


main()
