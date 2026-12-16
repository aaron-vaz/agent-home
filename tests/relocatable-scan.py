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
ALLOWED_FORMS = ("${AGENT_HOME:-$HOME/.agents}", "${AGENT_HOME:-~/.agents}")
SKIP_PREFIXES = ("kb/entries/", "kb/learn/evals/cases/")
SKIP_FILES = {"cutover.sh", "rollback.sh", "tests/test-cutover.sh"}
LEGACY_RUNBOOK = ("docs/runbooks.md", "## Move a machine from the dotfiles layout")
DEFAULT_FORM = "~/.agents"  # default-layout fixture
FIXTURE_MARKER = "# default-layout fixture"
# Only install.sh may name the default clone outside prose: it looks there for the previous root.
SOURCE_MARKERS = {"install.sh": "# legacy ~/.agents"}  # default-layout fixture
# kb/evals builds a throwaway home with its own copy of the repo at home/.agents.
THROWAWAY_PREFIX = "kb/evals/"
THROWAWAY = re.compile(r'home/\.agents/?|\$EVAL_HOME/\.agents/?|EVAL_HOME"\]\)\s*/\s*"\.agents"')


def is_test_file(path):
    parts = path.split("/")
    name = parts[-1]
    return "tests" in parts[:-1] or "test" in parts[:-1] or name.startswith(("test-", "test_"))


def in_throwaway(line, match):
    """True when the match sits inside the runner's throwaway-home path (home/.agents of a run)."""
    return any(span.start() <= match.start() and match.end() <= span.end() for span in THROWAWAY.finditer(line))


def in_code_span(line, start):
    return line[:start].count("`") % 2 == 1


def default_prose(path, line, match, in_fence):
    """True for the bare default location named in a prose sentence that says "by default"."""
    if in_fence or not path.endswith(".md") or "by default" not in line:
        return False
    if match.group(0) != DEFAULT_FORM:
        return False
    if not in_code_span(line, match.start()):
        return True
    open_tick = line.rfind("`", 0, match.start())
    close_tick = line.find("`", match.end())
    return line[open_tick + 1:close_tick] == DEFAULT_FORM


def main():
    paths = [p for p in sys.stdin.buffer.read().decode("utf-8").split("\0") if p]
    scanned = 0
    fixtures = 0
    throwaway = 0
    sourced = 0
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
        in_fence = False
        for number, raw in enumerate(text.splitlines(), 1):
            if path == LEGACY_RUNBOOK[0] and raw.startswith("## "):
                legacy = raw.startswith(LEGACY_RUNBOOK[1])
            if legacy:
                continue
            if raw.lstrip().startswith("```"):
                in_fence = not in_fence
            line = raw
            for form in ALLOWED_FORMS:
                line = line.replace(form, "")
            matches = list(BAD.finditer(line))
            if not matches:
                continue
            if FIXTURE_MARKER in raw and is_test_file(path):
                fixtures += 1
                continue
            if SOURCE_MARKERS.get(path, "\0") in raw:
                sourced += 1
                continue
            if path.startswith(THROWAWAY_PREFIX) and all(in_throwaway(line, m) for m in matches):
                throwaway += 1
                continue
            if all(default_prose(path, line, m, in_fence) for m in matches):
                continue
            print("HIT %s:%d: %s" % (path, number, raw.strip()[:120]))
    print(
        "scanned %d files, allowed: %d default-layout fixture lines, %d throwaway-home lines, %d install.sh lines"
        % (scanned, fixtures, throwaway, sourced)
    )


main()
