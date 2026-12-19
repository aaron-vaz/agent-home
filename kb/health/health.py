"""Mnemosyne health data: eight cards, the snapshot, and its text forms. Python 3.9, stdlib only.

The snapshot holds counts, levels and fixed codes only (never slugs, queries, paths or exception text).
Import from another kb/ script: sys.path.insert(0, <kb dir>) (never kb/health itself), then `from health import health`.
"""
from __future__ import annotations

import calendar
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

_KB = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if _KB not in sys.path:
    sys.path.insert(0, _KB)
import kb_events  # noqa: E402
import paths  # noqa: E402

REVIEWER_WARN_HOURS = 36
REVIEWER_BAD_DAYS = 7
SESSION_PUSH_BUDGET_MS = 3000
RULE_PUSH_BUDGET_MS = 2000
ACTION_PUSH_BUDGET_MS = 2000
SELFTEST_BUDGET_MS = 3000
PUSH_FAIL_WARN_RATIO = 0.05
PUSH_LATE_WARN_RATIO = 0.20
EVENT_WINDOW_DAYS = 7
RECORDING_STALE_DAYS = 7
BACKUP_WARN_DAYS = 2
SNAPSHOT_MAX_AGE_S = 3600
AUDIT_TIMEOUT_S = 60
TOOL_TIMEOUT_S = 10
SNAPSHOT_VERSION = 1
LINE_MAX = 200

LEVELS = ("neutral", "ok", "warn", "bad")
CARD_ORDER = ("hooks", "recording", "kb-store", "index", "reviewer-run", "reviewer-token", "reviewer-schedule", "backups")
TITLES = {
    "hooks": "Hooks",
    "recording": "Recording",
    "kb-store": "KB store",
    "index": "Index and search",
    "reviewer-run": "Reviewer last run",
    "reviewer-token": "Reviewer token",
    "reviewer-schedule": "Reviewer schedule",
    "backups": "Backups",
}
REASON_TEXT = {
    "card-error": "this check failed to run",
    "no-events": "no events recorded yet",
    "hooks-json-invalid": "hooks.json does not parse",
    "hook-script-missing": "a hook script is missing or not executable",
    "stable-link-missing": "the stable home link is missing",
    "selftest-failed": "the session hook self-test failed",
    "selftest-slow": "the session hook self-test is over its time budget",
    "push-failures": "more than 5% of session pushes timed out or failed",
    "push-late": "more than 20% of session pushes were late",
    "log-absent": "the events log is not created yet",
    "log-dir-unwritable": "the events log directory is not writable",
    "log-mode-open": "the events log directory or file is open to group or others",
    "log-stale": "the newest event is older than 7 days",
    "audit-failed": "the KB audit failed",
    "audit-unavailable": "the KB audit could not run",
    "audit-warnings": "the KB audit reports warnings",
    "index-absent": "the search index is not built yet",
    "index-unreadable": "the search index is unreadable",
    "semantic-not-installed": "semantic search is not installed",
    "semantic-not-built": "the semantic index is not built",
    "semantic-status-failed": "the semantic index status could not be read",
    "private-absent": "the private store is absent",
    "reviewer-status-unreadable": "the reviewer status could not be read",
    "no-token": "no reviewer token is set",
    "reviewer-never-run": "the reviewer never ran",
    "reviewer-failed": "the last reviewer run failed",
    "reviewer-auth-failed": "the reviewer token was refused",
    "reviewer-time-cap": "the last reviewer run hit the time cap",
    "reviewer-spend-cap": "the last reviewer run hit the spend cap",
    "reviewer-busy": "the last reviewer run found the reviewer busy",
    "reviewer-interrupted": "the last reviewer run was interrupted",
    "reviewer-result-unknown": "the last reviewer result is unknown",
    "reviewer-failures": "the reviewer failed 1 or 2 times in a row",
    "reviewer-failures-repeated": "the reviewer failed 3 or more times in a row",
    "reviewer-failed-permanently": "some sessions failed permanently",
    "reviewer-overdue": "the last reviewer run started more than 36 hours ago",
    "reviewer-stale": "the last reviewer run started more than 7 days ago",
    "token-unknown": "the reviewer token state is unknown",
    "token-expiring": "the reviewer token expires soon",
    "token-no-meta": "the reviewer token has no expiry record",
    "token-expired": "the reviewer token has expired",
    "token-meta-unreadable": "the reviewer token expiry record is unreadable",
    "no-scheduler": "no scheduler (launchctl or systemctl) is available",
    "schedule-unknown": "the schedule state is unknown",
    "schedule-not-loaded": "the schedule file is missing or not loaded",
    "state-dir-mismatch": "the schedule and this shell use different state directories",
    "backup-not-tracked": "no store has a git remote to check",
    "backup-uncommitted": "entry changes are uncommitted for more than 2 days",
    "backup-unpushed": "entry commits are unpushed for more than 2 days",
}

SEARCH_KINDS = ("fts", "list", "exact", "semantic", "hybrid")
_COUNTED_KINDS = ("fts", "list", "exact")
_PUSH_STATUSES = ("ok", "empty", "late", "timeout", "error", "partial", "skipped")
_REVIEWER_RESULTS = ("ok", "running", "time-cap", "spend-cap", "failed", "auth-failed", "busy", "interrupted")
_AUDIT_LABELS = (
    ("Stale entries marked", "stale_marked"),
    ("Prune candidates", "prune_candidates"),
    ("Untagged evergreen", "untagged_evergreen"),
    ("Nested-schema", "nested_schema"),
    ("Missing metadata", "missing_metadata"),
    ("Long descriptions", "long_descriptions"),
    ("Invalid critical", "invalid_critical"),
    ("Mandatory context over budget", "mandatory_over_budget"),
    ("Duplicate slugs", "duplicate_slugs"),
    ("Unfiled entries", "unfiled"),
    ("Misfiled entries", "misfiled"),
)
_AUDIT_WARNING_KEYS = ("long_descriptions", "invalid_critical", "mandatory_over_budget", "unfiled", "misfiled")
_HOOK_COMMAND = re.compile(r'^"\$\{CLAUDE_PLUGIN_ROOT\}"/\.\./hooks/([A-Za-z0-9._-]+)$')
_KV = re.compile(r"^([a-z_]+): ?(.*)$")
_TIME = "%Y-%m-%dT%H:%M:%SZ"
_UNSAFE = re.compile(r"[^\x20-\x7e]")


# ---------------------------------------------------------------- basics

def _env(environ):
    return os.environ if environ is None else environ


def _now(now):
    return time.time() if now is None else now


def _rank(level):
    return LEVELS.index(level) if level in LEVELS else 0


def worst(levels):
    """Worst non-neutral level; neutral when there is none."""
    best = "neutral"
    for level in levels:
        if level != "neutral" and _rank(level) > _rank(best):
            best = level
    return best


def monitor_dir(environ=None):
    return os.path.dirname(kb_events.log_path(environ))


def _snapshot_path(environ=None):
    return os.path.join(monitor_dir(environ), "health.json")


def _root(environ):
    return _env(environ).get("KB_HEALTH_ROOT") or os.path.dirname(_KB)


def _kb_dir(environ):
    return os.path.join(_root(environ), "kb")


def _parse_time(text):
    try:
        return calendar.timegm(time.strptime(text.strip(), _TIME))
    except (ValueError, AttributeError):
        return None


# ---------------------------------------------------------------- subprocess

def _run(argv, environ, timeout=TOOL_TIMEOUT_S, drop=(), extra=None, cwd=None):
    """(returncode, stdout) or None when it could not run or timed out. Fixed argv, no shell, no stdin."""
    try:
        env = {k: v for k, v in _env(environ).items() if k not in drop}
        env["KB_EVENT_ACTOR"] = "monitor"
        env.update(extra or {})
        program = argv[0]
        if os.sep not in program:
            program = shutil.which(program, path=env.get("PATH") or os.defpath)
            if not program:
                return None
        done = subprocess.run([program] + list(argv[1:]), shell=False, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout,
                              env=env, cwd=cwd, check=False)
        return done.returncode, done.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


_LEARN_DROP = ("KB_LEARN_STATE", "XDG_STATE_HOME", "AGENT_EVALS_CONFIG_DIR")


def _kb_learn(environ):
    return _env(environ).get("KB_HEALTH_KB_LEARN") or os.path.join(_KB, "kb-learn")


def _kv(text):
    out = {}
    for line in text.splitlines():
        found = _KV.match(line)
        if found and found.group(1) not in out:
            out[found.group(1)] = found.group(2).strip()
    return out


def _to_int(text, default=0):
    found = re.match(r"[0-9]+", text or "")
    return int(found.group(0)) if found else default


class _Ctx:
    def __init__(self, environ, now):
        self.environ = dict(_env(environ))
        self.now = _now(now)
        self.root = _root(self.environ)
        self.kb = os.path.join(self.root, "kb")
        self.rows = []
        self.skipped = 0
        self._status = False
        self._schedule = False

    def window_rows(self):
        cutoff = time.strftime(kb_events.TS_FORMAT, time.gmtime(self.now - EVENT_WINDOW_DAYS * 86400))
        return [row for row in self.rows if row["ts"] >= cutoff]

    def reviewer_status(self):
        """Parsed `kb-learn status`, or None when unreadable."""
        if self._status is False:
            self._status = None
            result = _run([_kb_learn(self.environ), "status"], self.environ, drop=_LEARN_DROP)
            if result and result[0] == 0:
                parsed = _kv(result[1])
                if "token" in parsed or "last_run" in parsed:
                    self._status = parsed
        return self._status

    def schedule_status(self):
        if self._schedule is False:
            self._schedule = None
            result = _run([_kb_learn(self.environ), "schedule", "status"], self.environ)
            if result and result[0] == 0:
                self._schedule = result[1]
        return self._schedule


class _Acc:
    def __init__(self):
        self.items = []
        self.figures = {}

    def add(self, code, level):
        self.items.append((code, level))

    def done(self, base="ok"):
        level = base
        for _, item_level in self.items:
            if _rank(item_level) > _rank(level):
                level = item_level
        return level, [code for code, _ in self.items], self.figures


# ---------------------------------------------------------------- events

def _counts(rows, key):
    out = {}
    for row in rows:
        out[row[key]] = out.get(row[key], 0) + 1
    return out


def _usage(rows, skipped):
    searches = 0
    by_kind = {}
    hits = empty = opens = 0
    for row in kb_events.usage_only(rows):
        if row["event"] == "open":
            opens += 1
            continue
        if row["event"] != "search":
            continue
        searches += 1
        kind = row["kind"] if row["kind"] in SEARCH_KINDS else "other"
        by_kind[kind] = by_kind.get(kind, 0) + 1
        if kind not in _COUNTED_KINDS:
            continue
        if row["status"] == "ok" and row["n"] > 0:
            hits += 1
        elif row["status"] == "empty" or row["n"] == 0:
            empty += 1
    return {"days": EVENT_WINDOW_DAYS, "searches": searches, "searches_by_kind": by_kind,
            "search_hits": hits, "search_empty": empty, "opens": opens, "skipped_rows": skipped}


def _pushes(rows):
    pushes = [row for row in rows if row["event"] == "push"]
    session = [row for row in pushes if row["kind"] == "session"]
    status = _counts(session, "status")
    out = {"days": EVENT_WINDOW_DAYS, "session": len(session)}
    for name in _PUSH_STATUSES:
        out["session_" + name] = status.get(name, 0)
    out["rule"] = sum(1 for row in pushes if row["kind"] == "rule")
    out["action"] = sum(1 for row in pushes if row["kind"] == "action")
    out["guard"] = sum(1 for row in rows if row["event"] == "guard")
    out["repush"] = sum(1 for row in pushes if row["kind"] == "repush")
    return out


# ---------------------------------------------------------------- cards

def selftest(environ=None):
    """Run the SessionStart hook in a scratch dir with events off. Returns (ok, milliseconds)."""
    env = _env(environ)
    root = _root(env)
    hook = env.get("KB_HEALTH_SESSION_HOOK") or os.path.join(root, "adapters", "claude", "hooks", "kb-session-context.sh")
    started = time.monotonic()
    scratch = tempfile.mkdtemp(prefix="mnemosyne-selftest-")
    try:
        extra = {"KB_EVENTS": "off"}
        try:
            deadline = min(int(env.get("KB_HOOK_DEADLINE", "")), 8)
        except ValueError:
            deadline = 8
        extra["KB_HOOK_DEADLINE"] = str(deadline)
        result = _run([hook], env, TOOL_TIMEOUT_S, drop=("CLAUDE_ENV_FILE",), extra=extra, cwd=scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    ms = int((time.monotonic() - started) * 1000)
    if result is None or result[0] != 0:
        return False, ms
    first = result[1].split("\n", 1)[0]
    return first.startswith("mnemosyne root:"), ms


def _hook_names(node, names):
    if isinstance(node, dict):
        command = node.get("command")
        if isinstance(command, str):
            found = _HOOK_COMMAND.match(command.strip())
            if found:
                names.add(found.group(1))
        for value in node.values():
            _hook_names(value, names)
    elif isinstance(node, list):
        for value in node:
            _hook_names(value, names)


def card_hooks(ctx):
    acc = _Acc()
    root = ctx.root
    checked = missing = 0
    try:
        with open(os.path.join(root, "adapters", "claude", "plugin", "hooks", "hooks.json"), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        names = set()
        _hook_names(data, names)
        for name in sorted(names):
            checked += 1
            script = os.path.join(root, "adapters", "claude", "hooks", name)
            if not (os.path.isfile(script) and os.access(script, os.X_OK)):
                missing += 1
    except (OSError, ValueError):
        acc.add("hooks-json-invalid", "bad")
    if missing:
        acc.add("hook-script-missing", "bad")
    acc.figures["scripts_checked"] = checked
    acc.figures["scripts_missing"] = missing

    home = os.path.join(paths.config_dir(ctx.environ), "home")
    if not os.path.isfile(os.path.join(os.path.realpath(home), "kb", "search-kb.sh")):
        acc.add("stable-link-missing", "warn")

    ok, ms = selftest(ctx.environ)
    acc.figures["selftest_ms"] = ms
    if not ok:
        acc.add("selftest-failed", "bad")
    elif ms > SELFTEST_BUDGET_MS:
        acc.add("selftest-slow", "warn")

    rows = ctx.window_rows()
    push = _pushes(rows)
    hook_rows = [row for row in rows if row["event"] == "hook"]
    failures = push["session_timeout"] + push["session_error"]
    acc.figures["session_pushes"] = push["session"]
    acc.figures["push_failures"] = failures
    acc.figures["push_late"] = push["session_late"]
    acc.figures["hook_errors"] = sum(1 for row in hook_rows if row["status"] == "error")
    if push["session"] and failures / push["session"] > PUSH_FAIL_WARN_RATIO:
        acc.add("push-failures", "warn")
    if push["session"] and push["session_late"] / push["session"] > PUSH_LATE_WARN_RATIO:
        acc.add("push-late", "warn")
    if not acc.items and not any(row["event"] in ("push", "hook") for row in rows):
        acc.add("no-events", "neutral")
        return "neutral", ["no-events"], acc.figures
    return acc.done()


def card_recording(ctx):
    acc = _Acc()
    log = kb_events.log_path(ctx.environ)
    directory = os.path.dirname(log)
    rows = ctx.window_rows()
    acc.figures["rows_7d"] = len(rows)
    acc.figures["skipped_rows"] = ctx.skipped
    if not os.path.isfile(log):
        return "neutral", ["log-absent"], acc.figures
    if not os.access(directory, os.W_OK):
        acc.add("log-dir-unwritable", "bad")
    try:
        open_bits = (os.stat(directory).st_mode & 0o077) or (os.stat(log).st_mode & 0o077)
    except OSError:
        open_bits = 0
    if open_bits:
        acc.add("log-mode-open", "warn")
    if ctx.rows and not rows:
        acc.add("log-stale", "warn")
    return acc.done()


def card_kb_store(ctx):
    acc = _Acc()
    audit = ctx.environ.get("KB_HEALTH_AUDIT") or os.path.join(_KB, "audit-kb.sh")
    result = _run([audit], ctx.environ, AUDIT_TIMEOUT_S)
    if result is None or result[0] not in (0, 1):
        return "bad", ["audit-unavailable"], {}
    summary = result[1].split("=== Summary ===", 1)[-1]
    for line in summary.splitlines():
        found = re.match(r"^\s*(.+?):\s+([0-9]+)\s*$", line)
        if not found:
            continue
        for label, key in _AUDIT_LABELS:
            if found.group(1).startswith(label):
                acc.figures[key] = int(found.group(2))
                break
    if result[0] == 1:
        acc.add("audit-failed", "bad")
    if any(acc.figures.get(key, 0) > 0 for key in _AUDIT_WARNING_KEYS):
        acc.add("audit-warnings", "warn")
    return acc.done()


def _readable(path):
    try:
        with open(path, "rb") as handle:
            handle.read(16)
        return True
    except OSError:
        return False


def card_index(ctx):
    acc = _Acc()
    present = [name for name in ("index.tsv", "index.db") if os.path.exists(os.path.join(ctx.kb, name))]
    acc.figures["index_files"] = len(present)
    if not present:
        return "neutral", ["index-absent"], acc.figures
    if not all(_readable(os.path.join(ctx.kb, name)) for name in present):
        acc.add("index-unreadable", "bad")
    env = ctx.environ
    home = env.get("KB_SEMANTIC_HOME") or os.path.join(env.get("HOME") or os.path.expanduser("~"), ".local", "share", "agent-kb")
    python = env.get("KB_SEMANTIC_PYTHON") or os.path.join(home, "venv", "bin", "python")
    script = os.path.join(ctx.kb, "kb_semantic.py")
    private = env.get("KB_PRIVATE_DIR") or os.path.join(ctx.kb, "private")
    if not (os.path.isfile(python) and os.access(python, os.X_OK) and os.path.isfile(script)):
        acc.add("semantic-not-installed", "neutral")
    else:
        result = _run([python, script, "status", "--kb-root", ctx.kb, "--private-dir", private], env)
        if result is not None and result[0] == 3:
            acc.add("semantic-not-installed", "neutral")
        elif result is None or result[0] != 0:
            acc.add("semantic-status-failed", "warn")
        elif "not built" in result[1].splitlines():
            acc.add("semantic-not-built", "warn")
    if not os.path.isdir(private):
        acc.add("private-absent", "neutral")
    return acc.done()


def _review_state(ctx):
    """(state, parsed): state is unreadable, no-token or a dict of fields."""
    parsed = ctx.reviewer_status()
    if parsed is None:
        return "unreadable", None
    if parsed.get("token") == "no-token":
        return "no-token", parsed
    return "ok", parsed


def card_reviewer_run(ctx):
    state, parsed = _review_state(ctx)
    if state == "unreadable":
        return "bad", ["reviewer-status-unreadable"], {}
    if state == "no-token":
        return "neutral", ["no-token"], {}
    acc = _Acc()
    failures = _to_int(parsed.get("consecutive_failures"))
    permanent = _to_int(parsed.get("failed_permanently"))
    acc.figures["consecutive_failures"] = failures
    acc.figures["failed_permanently"] = permanent
    last = parsed.get("last_run", "")
    result = "never"
    age = None
    if last != "never":
        found = re.match(r"^(\S+)(?: \((.*)\))?$", last)
        age = _parse_time(found.group(1)) if found else None
        result = (found.group(2) or "unknown") if found else "unknown"
    if last == "never":
        acc.add("reviewer-never-run", "warn")
    elif result in ("failed", "auth-failed"):
        acc.add("reviewer-" + result, "bad")
    elif result in ("time-cap", "spend-cap", "busy", "interrupted"):
        acc.add("reviewer-" + result, "warn")
    elif result not in ("ok", "running"):
        acc.add("reviewer-result-unknown", "warn")
    acc.figures["result"] = result if result in _REVIEWER_RESULTS or result == "never" else "unknown"
    if parsed.get("auth_failed", "").startswith("yes") and not any(c == "reviewer-auth-failed" for c, _ in acc.items):
        acc.add("reviewer-auth-failed", "bad")
    if failures >= 3:
        acc.add("reviewer-failures-repeated", "bad")
    elif failures >= 1:
        acc.add("reviewer-failures", "warn")
    if permanent > 0:
        acc.add("reviewer-failed-permanently", "warn")
    if age is not None:
        hours = int(max(0, ctx.now - age) // 3600)
        acc.figures["hours_since_start"] = hours
        if hours > REVIEWER_BAD_DAYS * 24:
            acc.add("reviewer-stale", "bad")
        elif hours > REVIEWER_WARN_HOURS:
            acc.add("reviewer-overdue", "warn")
    return acc.done()


def card_reviewer_token(ctx):
    state, parsed = _review_state(ctx)
    if state == "unreadable":
        return "neutral", ["token-unknown"], {}
    token = parsed.get("token", "")
    figures = {}
    if token == "no-token":
        return "neutral", ["no-token"], figures
    if token in ("ok", "warn", "expired"):
        figures["days_left"] = _to_int(parsed.get("token_days_left"))
    if token == "ok":
        return "ok", [], figures
    if token == "warn":
        return "warn", ["token-expiring"], figures
    if token == "no-meta":
        return "warn", ["token-no-meta"], figures
    if token == "expired":
        return "bad", ["token-expired"], figures
    if token.startswith("unreadable"):
        return "bad", ["token-meta-unreadable"], figures
    return "neutral", ["token-unknown"], figures


def card_reviewer_schedule(ctx):
    state, _ = _review_state(ctx)
    if state == "no-token":
        return "neutral", ["no-token"], {"platform": "none"}
    text = ctx.schedule_status()
    if text is None:
        return "neutral", ["schedule-unknown"], {"platform": "none"}
    parsed = _kv(text)
    platform = parsed.get("schedule_platform", "")
    if platform.startswith("none"):
        return "neutral", ["no-scheduler"], {"platform": "none"}
    figures = {"platform": "launchd" if platform.startswith("macos") else "systemd" if platform.startswith("linux") else "none"}
    if figures["platform"] == "none":
        return "neutral", ["schedule-unknown"], figures
    acc = _Acc()
    acc.figures = figures
    files = [m.group(1) for m in re.finditer(r"^job_file: .*\((.*)\)\s*$", text, re.M)]
    loaded = parsed.get("job_loaded") if figures["platform"] == "launchd" else parsed.get("job_enabled")
    loaded = (loaded or "").split(" ")[0].strip(",")
    installed = bool(files) and all(f == "installed" for f in files)
    if (files and not installed) or loaded == "no":
        acc.add("schedule-not-loaded", "warn")
    if re.search(r"^warning:", text, re.M):
        acc.add("state-dir-mismatch", "warn")
    if acc.items:
        return acc.done()
    if installed and loaded == "yes":
        return "ok", [], figures
    return "neutral", ["schedule-unknown"], figures


def _git(ctx, directory, *args):
    result = _run(["git", "-C", directory] + list(args), ctx.environ, TOOL_TIMEOUT_S, extra={"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"})
    return result if result is not None and result[0] == 0 else None


def _changed_path(line):
    path = line[3:].split(" -> ")[-1].strip()
    if len(path) > 1 and path[0] == '"' and path[-1] == '"':
        path = path[1:-1]
    return path


def _backup_store(ctx, directory, entries_only):
    """None when there is nothing to check, else (old uncommitted count, old unpushed count)."""
    if not os.path.exists(os.path.join(directory, ".git")):
        return None
    ahead = _git(ctx, directory, "rev-list", "--count", "@{u}..HEAD")
    if ahead is None:
        return None
    limit = ctx.now - BACKUP_WARN_DAYS * 86400
    old_changes = 0
    status = _git(ctx, directory, "status", "--porcelain")
    for line in (status[1].splitlines() if status else []):
        path = _changed_path(line)
        if entries_only and not path.startswith("kb/entries"):
            continue
        try:
            if os.path.getmtime(os.path.join(directory, path)) < limit:
                old_changes += 1
        except OSError:
            continue
    old_commits = 0
    if _to_int(ahead[1].strip()) > 0:
        args = ["log", "@{u}..HEAD", "--format=%ct"] + (["--", "kb/entries"] if entries_only else [])
        log = _git(ctx, directory, *args)
        for line in (log[1].splitlines() if log else []):
            if line.strip().isdigit() and int(line) < limit:
                old_commits += 1
    return old_changes, old_commits


def card_backups(ctx):
    acc = _Acc()
    stores = (("private", ctx.environ.get("KB_PRIVATE_DIR") or os.path.join(ctx.kb, "private"), False), ("repo", ctx.root, True))
    checked = 0
    for name, directory, entries_only in stores:
        found = _backup_store(ctx, directory, entries_only)
        if found is None:
            continue
        checked += 1
        acc.figures[name + "_uncommitted_old"] = found[0]
        acc.figures[name + "_unpushed_old"] = found[1]
        if found[0] and not any(c == "backup-uncommitted" for c, _ in acc.items):
            acc.add("backup-uncommitted", "warn")
        if found[1] and not any(c == "backup-unpushed" for c, _ in acc.items):
            acc.add("backup-unpushed", "warn")
    acc.figures["stores_checked"] = checked
    if not checked:
        return "neutral", ["backup-not-tracked"], acc.figures
    return acc.done()


def run_card(card_id, function, ctx):
    """One card; an exception gives level bad with the fixed code card-error (never its text)."""
    try:
        level, reasons, figures = function(ctx)
    except Exception:
        level, reasons, figures = "bad", ["card-error"], {}
    return {"id": card_id, "title": TITLES[card_id], "level": level, "reasons": list(reasons), "figures": dict(figures)}


# ---------------------------------------------------------------- snapshot

def collect(environ=None, now=None):
    ctx = _Ctx(environ, now)
    ctx.rows, ctx.skipped = kb_events.read_events(days=None, environ=ctx.environ)
    window = ctx.window_rows()
    functions = (card_hooks, card_recording, card_kb_store, card_index, card_reviewer_run,
                 card_reviewer_token, card_reviewer_schedule, card_backups)
    cards = [run_card(card_id, function, ctx) for card_id, function in zip(CARD_ORDER, functions)]
    return {
        "version": SNAPSHOT_VERSION,
        "generated": time.strftime(_TIME, time.gmtime(ctx.now)),
        "level": worst(card["level"] for card in cards),
        "cards": cards,
        "usage": _usage(window, ctx.skipped),
        "pushes": _pushes(window),
    }


def write_snapshot(snapshot, environ=None):
    """Atomic, mode 600, dir 700. Returns the path, or None when the monitor dir is inside the clone."""
    return write_private_file("health.json", json.dumps(snapshot, indent=2, sort_keys=True) + "\n", environ)


def write_private_file(name, text, environ=None):
    path = os.path.join(monitor_dir(environ), name)
    if kb_events._inside_clone(path):
        return None
    directory = os.path.dirname(path)
    old_umask = os.umask(0o077)
    try:
        kb_events._make_dirs(directory)
        tmp = os.path.join(directory, ".%s-%s.tmp" % (name, secrets.token_hex(6)))
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.lexists(tmp):
                os.remove(tmp)
    finally:
        os.umask(old_umask)
    return path


def load_snapshot(environ=None):
    """The cached snapshot, or None when missing, unreadable or not a v1 snapshot."""
    try:
        with open(_snapshot_path(environ), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != SNAPSHOT_VERSION or not isinstance(data.get("cards"), list):
        return None
    return data


def snapshot_age_seconds(snapshot, now=None):
    """Seconds since the snapshot was generated, or None when it has no readable time."""
    stamp = _parse_time(snapshot.get("generated")) if isinstance(snapshot, dict) and isinstance(snapshot.get("generated"), str) else None
    return None if stamp is None else _now(now) - stamp


# ---------------------------------------------------------------- text

def _clean(value):
    return _UNSAFE.sub("", str(value))


def _reason_text(code):
    return _clean(REASON_TEXT.get(code, code))


def format_line(snapshot):
    """One line, at most 200 characters, for warn or bad; "" otherwise."""
    if not isinstance(snapshot, dict):
        return ""
    level = snapshot.get("level")
    if level not in ("warn", "bad"):
        return ""
    cards = [c for c in snapshot.get("cards", []) if isinstance(c, dict) and c.get("level") in ("warn", "bad")]
    cards.sort(key=lambda c: -_rank(c["level"]))
    head = "Mnemosyne: %s: " % level
    tail = " - run kb/mnemosyne status"
    parts = []
    for card in cards:
        reasons = card.get("reasons") if isinstance(card.get("reasons"), list) else []
        first = _reason_text(reasons[0]) if reasons else _clean(card["level"])
        part = "%s (%s)" % (_clean(card.get("title", card.get("id", "?"))), first)
        candidate = "; ".join(parts + [part])
        if len(head + candidate + tail) > LINE_MAX:
            if not parts:
                room = LINE_MAX - len(head) - len(tail) - 3
                parts.append(part[:max(room, 0)] + "...")
            break
        parts.append(part)
    return head + "; ".join(parts) + tail


def format_text(snapshot):
    lines = ["Mnemosyne: %s" % _clean(snapshot.get("level", "neutral")).upper()]
    for card in snapshot.get("cards", []):
        reasons = " ".join(_reason_text(code) + "." for code in card.get("reasons", []))
        title = _clean(card.get("title", card.get("id", "?")))
        lines.append("%s: %s%s" % (title, _clean(card.get("level", "neutral")), " - " + reasons if reasons else ""))
    usage = snapshot.get("usage", {})
    kinds = ", ".join("%s %s" % (_clean(k), _clean(v)) for k, v in sorted(usage.get("searches_by_kind", {}).items()))
    lines.append("Usage (%s d): %s searches%s, %s with results, %s empty, %s opens" % (
        usage.get("days", EVENT_WINDOW_DAYS), usage.get("searches", 0), " (" + kinds + ")" if kinds else "",
        usage.get("search_hits", 0), usage.get("search_empty", 0), usage.get("opens", 0)))
    if usage.get("skipped_rows"):
        lines.append("Skipped log rows: %s" % usage["skipped_rows"])
    push = snapshot.get("pushes", {})
    lines.append("Pushes (%s d): session %s (ok %s, empty %s, late %s, timeout %s, error %s, partial %s, skipped %s), rule %s, action %s, guard %s" % (
        push.get("days", EVENT_WINDOW_DAYS), push.get("session", 0), push.get("session_ok", 0), push.get("session_empty", 0),
        push.get("session_late", 0), push.get("session_timeout", 0), push.get("session_error", 0),
        push.get("session_partial", 0), push.get("session_skipped", 0), push.get("rule", 0), push.get("action", 0),
        push.get("guard", 0)))
    lines.append("Reinjections after compaction (%s d): %s" % (push.get("days", EVENT_WINDOW_DAYS), push.get("repush", 0)))
    return "\n".join(lines)
