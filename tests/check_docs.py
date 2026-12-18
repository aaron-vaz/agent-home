#!/usr/bin/env python3
"""Checks local links, link anchors and backticked repo paths in the repo docs.

Usage: python3 -I tests/check_docs.py [file ...]
Without arguments it checks the doc set (see doc_set). Prints one problem per
line as "file:line: kind: target" and exits 1 if there is any.
"""

import fnmatch
import os
import re
import subprocess
import sys

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

# Docs that describe this repo. Skills, KB entries, eval cases and rules
# describe user projects, so their paths and links are examples, not claims.
INCLUDE = [
    "AGENTS.md", "*/AGENTS.md", "*/*/AGENTS.md", "*/*/*/AGENTS.md",
    "README.md", "*/README.md", "*/*/README.md", "*/*/*/README.md",
    "INSTALL.md", "*/INSTALL.md", "*/*/INSTALL.md",
    "CLAUDE.md", "*/CLAUDE.md", "*/*/CLAUDE.md",
    "docs/*.md", "docs/*/*.md", "docs/*/*/*.md",
    "adapters/*/agents.d/*.md", "adapters/*/references/*.md",
]
EXCLUDE = [
    "kb/entries/*", "skills/*", "kb/evals/cases/*", "kb/evals/fixtures/*",
    "adapters/*/rules/*", "adapters/*/skills/*", "adapters/*/extra-skills/*",
]
SKIP_CHARS = set("<*{$ ")
TRAILING = ".,;:)!?"

_ignored_cache = {}


def doc_set():
    out = subprocess.run(["git", "-C", ROOT, "ls-files"], capture_output=True, text=True, check=True).stdout
    files = []
    for rel in out.splitlines():
        if not any(fnmatch.fnmatchcase(rel, pattern) for pattern in INCLUDE):
            continue
        if any(fnmatch.fnmatchcase(rel, pattern) for pattern in EXCLUDE):
            continue
        files.append(rel)
    return sorted(files)


def is_ignored(rel):
    if rel not in _ignored_cache:
        result = subprocess.run(["git", "-C", ROOT, "check-ignore", "-q", rel], capture_output=True)
        _ignored_cache[rel] = result.returncode == 0
    return _ignored_cache[rel]


def lines_outside_fences(text):
    """Yield (line number, line) for lines that are not inside a fenced code block."""
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        match = re.match(r"\s*(`{3,}|~{3,})", line)
        if match:
            marker = match.group(1)[0]
            if fence is None:
                fence = marker
            elif fence == marker:
                fence = None
            continue
        if fence is None:
            yield number, line


def slug(heading):
    heading = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading.strip())
    heading = heading.lower()
    heading = re.sub(r"[^\w\- ]", "", heading)
    return heading.replace(" ", "-")


_anchor_cache = {}


def anchors(path):
    if path not in _anchor_cache:
        found = set()
        seen = {}
        with open(path, encoding="utf-8") as handle:
            for _, line in lines_outside_fences(handle.read()):
                match = re.match(r" {0,3}#{1,6}\s+(.*?)\s*#*\s*$", line)
                if not match:
                    continue
                base = slug(match.group(1))
                count = seen.get(base, 0)
                seen[base] = count + 1
                found.add(base if count == 0 else "%s-%d" % (base, count))
        _anchor_cache[path] = found
    return _anchor_cache[path]


# the forms that instruction files use for a path inside the clone; all mean ROOT here
HOME_FORMS = (
    "~/.config/mnemosyne/home/",
    "~/.config/agent-home/home/",  # legacy agent-home
)
MNEMOSYNE_PREFIXES = (
    "${MNEMOSYNE_HOME:-$HOME/.config/mnemosyne/home}/",
    "${MNEMOSYNE_HOME:-~/.config/mnemosyne/home}/",
    "${AGENT_HOME:-$HOME/.config/agent-home/home}/",  # legacy agent-home
    "${AGENT_HOME:-~/.config/agent-home/home}/",  # legacy agent-home
)
HOME_FORM = HOME_FORMS[0]


def top_level_entries():
    return {name for name in os.listdir(ROOT) if name != ".git"}


def repo_path_target(token, doc_dir, top):
    """Return the candidate absolute paths a backticked token names, or None if it is not a repo path claim.

    A token counts only when its first segment is a top-level repo entry, or exists in the
    doc's directory or one of its parents (docs name paths relative to their own folder).
    """
    for prefix in MNEMOSYNE_PREFIXES:
        if token.startswith(prefix):
            token = HOME_FORM + token[len(prefix):]
    if any(char in SKIP_CHARS for char in token) or "://" in token:
        return None
    token = re.sub(r":\d+(-\d+)?$", "", token.rstrip(TRAILING)).rstrip("/")
    if not token:
        return None
    home_form = next((form for form in HOME_FORMS if token.startswith(form)), None)
    from_home = home_form is not None
    if from_home:
        token = token[len(home_form):]
    elif token.startswith("./"):
        token = token[2:]
    if not token or token.startswith(("~", "/", "-", "..")):
        return None
    first = token.split("/")[0]
    if from_home:
        return [os.path.join(ROOT, token)]
    candidates = [os.path.join(ROOT, token)] if first in top else []
    directory = doc_dir
    while directory.startswith(ROOT) and directory != ROOT:
        if os.path.exists(os.path.join(directory, first)):
            candidates.append(os.path.join(directory, token))
        directory = os.path.dirname(directory)
    return candidates or None


def check_file(rel, problems):
    path = os.path.join(ROOT, rel)
    doc_dir = os.path.dirname(path)
    top = top_level_entries()
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    for number, line in lines_outside_fences(text):
        for match in re.finditer(r"\[[^\]]*\]\(([^)\s]+)\)", re.sub(r"`[^`]*`", "", line)):
            target = match.group(1)
            if re.match(r"[a-z][a-z0-9+.-]*:", target, re.I):
                continue
            link_path, _, fragment = target.partition("#")
            resolved = os.path.normpath(os.path.join(doc_dir, link_path)) if link_path else path
            if not os.path.exists(resolved):
                problems.append("%s:%d: broken-link: %s" % (rel, number, target))
            elif fragment and resolved.endswith(".md") and fragment.lower() not in anchors(resolved):
                problems.append("%s:%d: bad-anchor: %s" % (rel, number, target))
        for match in re.finditer(r"`([^`]+)`", line):
            token = match.group(1).strip()
            candidates = repo_path_target(token, doc_dir, top)
            if candidates is None or any(os.path.exists(c) for c in candidates):
                continue
            if any(is_ignored(os.path.relpath(c, ROOT)) for c in candidates):
                continue
            problems.append("%s:%d: missing-path: %s" % (rel, number, token))


def main(argv):
    files = []
    for arg in argv:
        resolved = os.path.realpath(arg)
        files.append(os.path.relpath(resolved, ROOT))
    if not files:
        files = doc_set()
    problems = []
    for rel in files:
        check_file(rel, problems)
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
